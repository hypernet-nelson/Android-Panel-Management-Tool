# 第三方元件授權聲明

Android Panel Management 內含下列第三方元件，各依其原授權條款散布。檔案皆為原廠發佈的原始檔，未經修改。

| 元件 | 檔案 | 版本 | 授權 | 來源 | 授權檔 |
|---|---|---|---|---|---|
| Android SDK Platform-Tools（adb） | `resources/adb/adb.exe`、`AdbWinApi.dll`、`AdbWinUsbApi.dll` | 36.0.0（adb 1.0.41，build 36.0.0-13206524） | Apache License 2.0 | <https://developer.android.com/tools/releases/platform-tools> | [`resources/adb/NOTICE.txt`](resources/adb/NOTICE.txt) |
| MinGW-w64 winpthreads | `resources/adb/libwinpthread-1.dll` | 隨 Platform-Tools 36.0.0 發佈的版本 | MIT 與 BSD 3-Clause | <https://www.mingw-w64.org/> | [`resources/adb/COPYING.winpthreads.txt`](resources/adb/COPYING.winpthreads.txt) |
| scrcpy-server | `resources/scrcpy/scrcpy-server` | 3.3.4 | Apache License 2.0 | <https://github.com/Genymobile/scrcpy> | [`resources/scrcpy/LICENSE.txt`](resources/scrcpy/LICENSE.txt) |

打包後的執行檔資料夾裡，這些授權檔在 `_internal\adb\` 與 `_internal\scrcpy\`。
