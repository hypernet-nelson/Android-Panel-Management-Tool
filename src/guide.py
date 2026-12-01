# -*- coding: utf-8 -*-
"""
Android Panel Management — 「說明與教學」頁內容
圖片放在 resources/guide/<android版本>/，由 QTextBrowser 的 searchPaths 載入。
每一段都有錨點（ANCHORS），設備狀態的「怎麼處理」會直接跳到對應段落。
"""

# 錨點 → 目錄上顯示的名稱
TOC = [
    ("before", "開始之前"),
    ("enable", "在面板上開啟 ADB"),
    ("usb", "用 USB 線開啟網路 ADB"),
    ("auth", "第一次連線：按「允許」"),
    ("add", "把面板加到工具"),
    ("faq", "常見問題"),
    ("security", "安全建議"),
    ("usage", "工具功能說明"),
]

# 設備狀態 → 教學錨點（7c 情境式指引使用）
STATE_HELP = {
    "noadb": ("faq-noadb", "這台面板在線上，但還沒開啟網路 ADB"),
    "unauthorized": ("faq-unauth", "面板還沒按「允許」這台電腦連線"),
    "offline": ("faq-offline", "連不到這台面板"),
}


def html(t, ver):
    acc, sub, line, panel, raised = t["accent"], t["sub"], t["line"], t["panel"], t["raised"]
    ok, warn, bad = t["ok"], t["warn"], t["bad"]

    def step(n, title, body, img=None, note=None):
        pic = (f'<p style="margin:8px 0 2px 0"><img src="{img}" width="560"></p>' if img else "")
        nt = f'<p style="color:{sub}; margin:4px 0 0 0">{note}</p>' if note else ""
        return (f'<table width="100%" cellspacing="0" cellpadding="0" style="margin:14px 0 4px 0"><tr>'
                f'<td width="34" valign="top"><table cellspacing="0" cellpadding="3"><tr>'
                f'<td width="24" align="center" bgcolor="{acc}"><span style="color:{t["on_accent"]}; '
                f'font-family:Bahnschrift; font-size:12pt; font-weight:bold">{n}</span></td></tr></table></td>'
                f'<td valign="top"><b style="font-size:11pt">{title}</b><br>{body}{pic}{nt}</td></tr></table>')

    def qa(anchor, q, a):
        return (f'<a name="{anchor}"></a><p style="margin:14px 0 2px 0"><b>{q}</b></p>'
                f'<div style="margin:0 0 0 2px">{a}</div>')

    toc = f'　<span style="color:{line}">|</span>　'.join(f'<a href="#{k}" style="color:{acc}; text-decoration:none">{v}</a>' for k, v in TOC)

    return f"""
<html><body style="line-height:150%">
<p style="color:{sub}">跳到：{toc}</p>

<a name="before"></a>
<h2>開始之前</h2>
<p>工具透過網路上的 <b>ADB</b>（Android 偵錯連線，port 5555）管理面板。一台面板要能被管理，需要三件事：</p>
<ol>
<li>面板和這台電腦在<b>同一個網段</b>（例如都是 192.168.1.x），或網路之間可以互通。</li>
<li>面板上已開啟 <b>USB 偵錯</b>與 <b>Open net adb</b>（網路 ADB）。出廠通常是關閉的，要到現場在面板上開一次。</li>
<li>第一次連線時，在面板上按<b>「允許」</b>這台電腦。</li>
</ol>
<p style="color:{sub}">設備清單的狀態會告訴你卡在哪一步：
<span style="color:{ok}">● 線上</span>　<span style="color:{warn}">● 未授權</span>（缺第 3 步）
<span style="color:{bad}">● 離線</span>（網路或電源）。掃描時標示「沒開 ADB」的是在線上但缺第 2 步的面板（目前可辨識 Qbic 面板）。</p>

<a name="enable"></a>
<h2>在面板上開啟 ADB</h2>
<p style="color:{sub}">任何 Android 面板都適用，原則都是：開啟「開發人員選項」→ 打開「USB 偵錯」與網路 ADB。以下畫面以 Qbic TD-1050 PRO（Android 10）為例，其他品牌的選單名稱或位置可能不同（例如網路 ADB 可能叫「無線偵錯」「ADB over network」或「Ethernet ADB」）。</p>
{step(1, "打開「設定」→「開發人員選項」",
      "在面板桌面打開「設定」，點左上角的「開發人員選項」（圖中 1）。面板正在播放內容時，先退回桌面。",
      "android10/01_settings.jpg",
      "看不到「開發人員選項」？到「關於平板電腦」，連點「版本號碼」7 次（見第 4 步圖中 B），回上一頁就會出現。")}
{step(2, "開啟「USB 偵錯」",
      "在「開發人員選項」往下捲到「偵錯」區塊，打開「USB 偵錯」（圖中 2）。頁面最上方的「開啟」也必須是開的。",
      "android10/02_debug.jpg")}
{step(3, "開啟「Open net adb」",
      "同一區塊打開「Open net adb」（Set net adb port to 5555，圖中 3）。這是讓工具<b>透過網路</b>連線的開關。")}
{step(4, "記下面板的 IP 位址",
      "回到「設定」→「關於平板電腦」，往下捲看「IP 位址」（圖中 A），例如 192.168.1.50。",
      "android10/03_about.jpg")}

<a name="usb"></a>
<h2>用 USB 線開啟網路 ADB</h2>
<p>面板的開發人員選項找不到網路 ADB 開關（例如 ASUS Tinker Board 2），或不確定怎麼開時，可以讓工具透過 USB 線幫你開：</p>
{step(1, "在面板上打開「USB 偵錯」",
      "照上一段第 1、2 步打開「開發人員選項」→「USB 偵錯」即可，網路 ADB 不用自己找。")}
{step(2, "用 USB 線接面板和這台電腦",
      "用<b>可以傳輸資料</b>的線（只能充電的線不行），接面板的 USB-C 或 Micro-USB（OTG）孔；一般 USB-A 孔是接鍵盤滑鼠用的，接那裡沒用。"
      "面板跳出「允許 USB 偵錯」時，勾「一律允許」再按「允許」。")}
{step(3, "在工具開啟精靈",
      "設備清單「新增」→「用 USB 線開啟網路 ADB」。工具會自動偵測面板並讀出 IP，確認 IP 後按<b>「開啟並加入清單」</b>。")}
{step(4, "拔線，換下一台",
      "看到「完成」就可以拔掉 USB 線，直接接下一台，精靈會自動偵測，可以連續處理多台。",
      note="有 root 的面板會設成重開機後仍保持開啟；沒有 root 的面板重開機後網路 ADB 會關掉，需要再接一次 USB。"
           "Windows 認不到面板時，可能需要安裝面板廠商的 USB 驅動。")}

<a name="auth"></a>
<h2>第一次連線：按「允許」</h2>
<p>工具第一次連到這台面板時，面板畫面會跳出<b>「要允許 USB 偵錯嗎？」</b>並顯示這台電腦的金鑰指紋：</p>
<ol>
<li>勾選<b>「一律允許透過這台電腦進行」</b>。</li>
<li>按<b>「允許」</b>。</li>
</ol>
<p>沒按之前，設備清單會顯示 <span style="color:{warn}">● 未授權</span>。按完之後在工具按「讀取資訊」即可。
沒勾「一律允許」的話，下次重開機又要再按一次。</p>

<a name="add"></a>
<h2>把面板加到工具</h2>
<ul>
<li><b>掃描網段</b>（建議）：設備清單上方「掃描網段」→ 選這台電腦所在的網段 → 開始。會偵測 ADB（5555）；Qbic 面板另外偵測 Web API（8080），沒開 ADB 的 Qbic 面板也會被找到並標示出來。</li>
<li><b>新增</b>：直接輸入 IP，也可以輸入範圍（192.168.1.234-246）或用逗號分隔多個。</li>
<li><b>新增 → 用 USB 線開啟網路 ADB</b>：面板還沒開網路 ADB 時，接 USB 線由工具幫你開並加入清單。</li>
<li>加入後選取設備按<b>「讀取資訊」</b>，會讀出型號、Android 版本、韌體、解析度、MAC，代表連線成功。</li>
</ul>

<a name="faq"></a>
<h2>常見問題</h2>
{qa("faq-notfound", "掃描找不到面板",
    "<ul><li>確認面板有開機、網路線有接，並看「關於平板電腦」的 IP 是否在掃描的網段內。</li>"
    "<li>電腦有多張網卡（Wi-Fi＋有線、VPN）時，掃描視窗要選和面板同一張網卡的網段。</li>"
    "<li>面板和電腦在不同網段時，掃描抓不到，請用「新增」直接輸入 IP。</li></ul>")}
{qa("faq-noadb", "顯示「沒開 ADB」",
    "面板在線上（Qbic 面板的 Web API 有回應），但 ADB（5555）沒開。請到面板上做"
    f'<a href="#enable" style="color:{acc}">「在面板上開啟 ADB」</a>的第 1～3 步，再重新掃描。'
    f'找不到網路 ADB 開關時，改用<a href="#usb" style="color:{acc}">「用 USB 線開啟網路 ADB」</a>。')}
{qa("faq-unauth", "顯示「未授權」",
    f'ADB 已開，但面板還沒允許這台電腦。看面板螢幕上的提示，照<a href="#auth" style="color:{acc}">「第一次連線」</a>按允許。'
    "提示沒出現或被關掉了：在工具對這台按「讀取資訊」重新連線，提示就會再跳出來。")}
{qa("faq-offline", "顯示「離線」",
    "<ul><li>面板沒電、網路線鬆脫，或 IP 變了（DHCP 重新分配）。到現場確認「關於平板電腦」的 IP。</li>"
    "<li>重開機後 Open net adb 被關掉：回開發人員選項確認開關仍是開的。</li>"
    "<li>經常變 IP 的面板，可在「網路」頁改成固定 IP。</li></ul>")}
{qa("faq-root", "有些功能顯示失敗：需要 root",
    "設定時間、乙太網路固定 IP、USB 封鎖等功能需要面板有 root 權限。商用看板面板（例如 Qbic）通常有，一般平板多半沒有；"
    "若某台失敗，執行紀錄會顯示原因；這類面板只能用不需 root 的功能（安裝 App、截圖、遠端操作等）。")}
{qa("faq-locked", "面板「設定」被密碼鎖住",
    "「設定」裡的「安全密碼」被啟用時，進設定會要求密碼。請向面板管理者或客戶取得密碼。")}

<a name="security"></a>
<h2>安全建議</h2>
<ul>
<li>網路 ADB 開啟時，同網段的任何電腦都能嘗試連線，只是仍要在面板上按「允許」才能操作。
面板放在客戶的封閉網路時通常可以保持開啟，方便日後遠端維護。</li>
<li>面板放在公共或訪客網路時，交機後建議關閉「Open net adb」，需要維護時再到現場打開。</li>
<li>面板若有管理用的 Web 介面或 API（例如 Qbic），預設密碼建議交機前修改。</li>
</ul>

<a name="usage"></a>
<h2>工具功能說明（v{ver}）</h2>
<h3>設備清單</h3>
<ul>
<li>大部分功能作用在<b>清單中選取的設備</b>（Ctrl / Shift 可複選）；沒選取時會詢問是否套用全部。</li>
<li>點 ★ 欄切換我的最愛；右鍵可重新命名、設定群組、遠端操作、刪除。</li>
<li>APK、圖片、檔案可以直接拖進視窗，會加到「安裝與傳檔」頁。</li>
</ul>
<h3>畫面牆／遠端操作（瀏覽器）</h3>
<ul>
<li><b>畫面牆</b>：同時查看多台面板目前畫面（每 2～30 秒更新）。</li>
<li><b>遠端操作</b>：即時串流畫面，滑鼠點擊、拖曳、滾輪；右鍵＝返回、中鍵＝首頁；鍵盤輸入英數，中文用上方輸入框。需要 Chrome 或 Edge。</li>
<li>遠端操作時按「面板螢幕：關」可讓實體螢幕熄滅，仍可在瀏覽器操作。</li>
</ul>
<h3>時間</h3>
<ul>
<li><b>這台電腦當 NTP 伺服器</b>：一鍵讓這台 Windows 提供校時服務（會跳出系統管理員確認），再按「套用到面板」讓面板向它對時；不需要網際網路。裝有 Kaspersky、McAfee 等防毒防火牆時，要在該軟體另外允許 UDP 123。Android 10 以下的面板會先同步一次電腦時間，重開機後才改由 NTP 對時。「復原」可改回原本的設定。</li>
<li>手動設定：跟電腦同步或自訂日期時間（需 root）。</li>
<li>NTP：設定面板的 NTP 伺服器並開啟自動對時，面板會自行校時（建議）。</li>
<li>自動同步：程式開著時，定時把電腦時間推送到面板；也可用 Windows 工作排程器執行 <code>AndroidPanelManagement.exe --sync-time</code>。</li>
</ul>
<h3>網路</h3>
<ul>
<li>乙太網路可切換 DHCP／固定 IP（寫入系統設定，<b>面板會重新開機</b>），改 IP 後清單會自動換成新 IP。</li>
<li>Wi-Fi 可開關、掃描、連線、忘記已儲存網路。</li>
</ul>
<p style="color:{sub}">執行紀錄符號：<span style="color:{ok}">✓ 成功</span>　<span style="color:{bad}">✗ 失敗</span>　<span style="color:{warn}">─ 離線</span></p>
</body></html>
"""
