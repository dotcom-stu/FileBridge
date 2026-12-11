# FileBridge：手机和电脑互传文件

在同一个 Wi-Fi（或电脑连手机热点）下，Windows 电脑和安卓手机可以互相传文件。不用数据线，不走外网，也不需要注册账号。

| 方向 | 怎么操作 |
|---|---|
| 电脑 → 手机 | 在电脑端点“添加文件”，手机 App 里点“连接 / 刷新”，再点文件即可下载到手机的 **下载 / Download** 文件夹 |
| 手机 → 电脑 | 在手机 App 点“选择手机文件 发送到电脑”，文件保存到电脑的 `下载\FileBridge` 文件夹（这个位置可以改） |
| 从相册 / 文件管理器分享 | 选中文件 → 分享 → **FileBridge 互传**，文件直接发到电脑 |
| 手机没装 App | 用手机浏览器打开电脑端显示的地址，比如 `http://192.168.1.5:8765`，同样能收发 |

其他功能：
- 手机点“自动查找电脑”就能找到电脑，用的是 UDP 广播
- 有 6 位配对码，同一局域网里的其他人不能随意访问
- 文件大小没有限制，传输时边读边写，大文件也不会占满内存

---

## 目录结构

```
FileBridge/
├── pc/                          电脑端（Python，只用标准库）
│   ├── filebridge_pc.py         主程序（带图形界面）
│   ├── build_exe.bat            双击打包成 FileBridge.exe
│   └── run_from_source.bat      不打包，直接运行
├── android/                     安卓端（Java，不依赖第三方库）
│   ├── app/src/main/java/com/filebridge/app/MainActivity.java
│   ├── app/src/main/AndroidManifest.xml
│   └── build_apk.bat            本机打包 APK
└── .github/workflows/build.yml  上传到 GitHub 后会自动生成 exe 和 apk
```

---

## 生成 exe 和 apk 安装包（下面两种方式选一种）

### 方式 A：用 GitHub 自动打包（推荐，电脑上什么都不用装）
1. 在 GitHub 新建一个仓库，把整个 `FileBridge` 文件夹的内容上传上去。网页上可以直接拖进去上传，记得包含 `.github` 文件夹。
2. 打开仓库的 **Actions** 页面，等 “Build FileBridge (exe + apk)” 跑完，大约 5 分钟。
3. 在这次运行页面底部的 **Artifacts** 里下载：
   - `FileBridge-Windows-exe` → 解压得到 **FileBridge.exe**
   - `FileBridge-Android-apk` → 解压得到 **FileBridge.apk**

### 方式 B：在自己电脑上打包
**exe：**
1. 安装 Python 3.9 或更高版本（python.org，安装时勾选 “Add Python to PATH”）
2. 双击 `pc\build_exe.bat`，生成的文件在 `pc\dist\FileBridge.exe`

**apk：**
1. 安装 Android Studio
2. 用 Android Studio 打开 `android` 文件夹，等它自动同步
3. 点菜单 **Build → Build Bundle(s) / APK(s) → Build APK(s)**
4. 生成的文件在 `android\app\build\outputs\apk\debug\app-debug.apk`

---

## 使用方法
1. 在电脑上双击 **FileBridge.exe**。第一次运行时 Windows 防火墙会弹窗，请勾选 **“专用网络”和“公用网络”** 并点“允许访问”。
2. 把 **FileBridge.apk** 发到手机上安装。如果手机提示“未知来源”，按提示允许即可。
3. 手机和电脑连同一个 Wi-Fi。打开手机 App，点 **自动查找电脑**，输入电脑端显示的 **配对码**，再点 **连接 / 刷新**。
4. 连上之后就可以互相传文件了。

## 常见问题
- **找不到电脑 / 连接失败**
  - 检查手机和电脑是不是连在同一个 Wi-Fi 上。有些路由器的“访客网络”或“AP 隔离”会阻止设备互相访问，需要关掉。
  - 检查 Windows 防火墙有没有允许 FileBridge：控制面板 → Windows Defender 防火墙 → 允许应用通过防火墙。
  - 自动查找不行的话，直接手动输入电脑端显示的地址，比如 `192.168.1.5:8765`。
- **端口 8765 被占用**：程序会自动换一个端口，以电脑端界面上显示的地址为准。
- **配置文件在哪**：在 `%APPDATA%\FileBridge\config.json`，里面保存了配对码、接收文件夹和共享列表。

## 通信协议（方便二次开发）
| 接口 | 说明 |
|---|---|
| `GET /api/info` | 电脑名称、版本号（不需要配对码） |
| `GET /api/files?pin=` | 共享文件列表 `{files:[{id,name,size,mtime}]}` |
| `GET /download?id=&pin=` | 下载文件 |
| `POST /upload` | 请求体是文件内容。请求头 `X-Pin` 放配对码，`X-Filename` 放 URL 编码后的文件名。支持 chunked |
| UDP `8764` | 手机广播 `FILEBRIDGE_DISCOVER`，电脑回复 `FILEBRIDGE|端口|电脑名` |
