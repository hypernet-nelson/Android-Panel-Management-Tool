# -*- coding: utf-8 -*-
"""把目前的程式整理成「可公開」的快照，commit 到本機 public 分支，可選擇推到 GitHub。

本機 main 保留完整歷史與看板；public 分支只含排除內部資料後的檔案，歷史各自獨立。
用法：
  python tools/sync_public.py            只更新本機 public 分支
  python tools/sync_public.py --push     更新後推到 origin 的 main
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCLUDE = ["config.json", "kanban", "legacy"]           # 不公開：設備清單、工作看板、舊版設定
# 推送前檢查清單放在不公開的 kanban/ 裡（清單本身就含敏感字串，不能寫在這個公開檔案）
LEAK_FILE = ROOT / "kanban" / "public_leak_patterns.txt"
# 其他只留本機、不公開的路徑，一行一個（清單本身也不公開）
EXTRA_EXCLUDE_FILE = ROOT / "kanban" / "public_exclude.txt"


def git(*args, env=None, check=True):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env)
    if check and r.returncode != 0:
        sys.exit(f"git {' '.join(args)} 失敗：{r.stderr.strip()}")
    return r.stdout.strip()


def main():
    if git("status", "--porcelain"):
        sys.exit("工作區有未提交的變更，請先 commit 再同步。")
    head = git("rev-parse", "--short", "HEAD")
    fd, idx = tempfile.mkstemp(prefix="public_index_")
    os.close(fd)
    os.remove(idx)
    env = dict(os.environ, GIT_INDEX_FILE=idx)
    try:
        git("read-tree", "HEAD", env=env)
        extra = [l.strip() for l in EXTRA_EXCLUDE_FILE.read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.lstrip().startswith("#")] if EXTRA_EXCLUDE_FILE.is_file() else []
        git("rm", "-r", "--cached", "--quiet", "--ignore-unmatch", *EXCLUDE, *extra, env=env)
        tree = git("write-tree", env=env)
    finally:
        if os.path.exists(idx):
            os.remove(idx)

    if not LEAK_FILE.is_file():
        sys.exit(f"找不到檢查清單 {LEAK_FILE}，為安全起見中止。")
    leak = [l.strip() for l in LEAK_FILE.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.lstrip().startswith("#")]
    hits = git("grep", "-I", "-l", "-E", "|".join(leak), tree, check=False) if leak else ""
    if hits:
        sys.exit("發現疑似內部資料，已中止：\n" + hits)

    parent = git("rev-parse", "--verify", "-q", "refs/heads/public", check=False)
    if parent and git("rev-parse", f"{parent}^{{tree}}") == tree:
        print("public 分支已是最新，沒有變更。")
    else:
        msg = f"Sync from {head}\n"
        args = ["commit-tree", tree, "-m", msg] + (["-p", parent] if parent else [])
        commit = git(*args)
        git("update-ref", "refs/heads/public", commit)
        print(f"public 分支已更新：{commit[:7]}（來源 {head}）")

    if "--push" in sys.argv:
        if not git("remote", check=False):
            sys.exit("還沒有設定 origin（GitHub 儲存庫）")
        r = subprocess.run(["git", "push", "origin", "public:main"], cwd=ROOT)
        sys.exit(r.returncode)


if __name__ == "__main__":
    main()
