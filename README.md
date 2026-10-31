# 奇谷米自动下单工具（Gugugaga）

奇谷米 App 的非官方单机终端工具。程序运行在本机，以账号为单位保存独立的设备指纹和登录态，支持商品查询、SKU/数量选择、实名购买人与收货地址管理、定时抢购、可选 DeepSeek 自动答题、代理切换、支付链接和本地/手机通知。

本项目是个人研究代码，接口依赖奇谷米 App 4.9.1 的行为，服务端或 App 更新后可能失效。请只使用自己的账号和合法授权的数据，并自行确认平台规则、购票规则及支付责任。

本程序旨在方便个人用户省去繁琐的答题步骤，快速自动化完成下单。

本程序不存在也不会开发任何提高并发，未授权获取数据，对系统发起渗透测试/网络攻击/高并发请求的行为。

本程序只能进行自动化票务下单，不能进行任何内容发布删除，福利领取，账号信息（除票务必须外）修改行为。

如侵犯您的合法权益，请联系miaowuawa【和谐】g mail.com（和谐换成@），我会在收到邮件的第一时间进行下架处理。

请注意合理使用，在本项目上添加违规功能，非法使用的后果由使用者本人自行承担。

## 环境要求

- Python 3.9 或更新版本；
- 能访问奇谷米；
- 一个奇谷米账号；
- 如使用自动答题，需要单独可用的 DeepSeek API Key 和对应答题材料；
- Windows 的 TTS 需要 `pywin32`，音频播放可选 `playsound3`。不使用这些通知方式时无需安装；
- 无图形界面模式不依赖 Tk/Qt、浏览器或终端模拟器，只有 SSH 也能运行。

## 安装与启动

当前代码按 `qigumi_grabber` 包名组织，克隆时请保留这个目录名，并从它的父目录启动模块。

### macOS / Linux

```bash
git clone https://github.com/miaowuawa/Gugugaga.git qigumi_grabber
cd qigumi_grabber
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cd ..
python -m qigumi_grabber
```

### Windows PowerShell

```powershell
git clone https://github.com/miaowuawa/Gugugaga.git qigumi_grabber
cd qigumi_grabber
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
cd ..
python -m qigumi_grabber
```

如果系统默认的 `python` 不是目标版本，请把命令中的 `python` 替换成 `python3`、`py` 或 Python 的完整路径。

## 启动模式（图形界面 / 无图形界面）

程序支持两种启动模式，并且在只通过 SSH 登录、没有 X11/Wayland 图形环境的
Linux 服务器上默认使用无图形界面模式：

| 模式 | 行为 | 适用场景 |
| --- | --- | --- |
| 图形界面 `gui` | 每个抢票任务尝试新开一个终端窗口显示进度 | 本机桌面 |
| 无图形界面 `headless` | 任务全部在当前终端进程内后台并发运行，主菜单 `6` 查看进度 | SSH、服务器、无桌面环境 |

启动方式和优先级（从高到低）：

```bash
python -m qigumi_grabber              # 自动检测：无图形环境时自动用 headless
python -m qigumi_grabber --headless   # 强制无图形界面（--no-gui 同义）
python -m qigumi_grabber --gui        # 强制图形界面（每个任务新终端窗口）

QIGUMI_UI_MODE=headless python -m qigumi_grabber   # 环境变量
```

也可以在程序内“设置 → 8 启动界面模式”中选择“自动 / 图形界面 / 无图形界面”，
选择会保存到 `config.json` 的 `ui_mode`。图形界面模式如果找不到可用终端
（例如 SSH、没有 `DISPLAY`、没有 `x-terminal-emulator`），会自动回退到
无图形界面模式，不会因此无法启动任务。

### SSH 下多任务抢票

无图形界面模式下没有“启动新窗口”这一步，所有任务都在同一个进程内用独立
线程运行，可以同时为多个账号抢票：

1. 正常登录所有账号并准备任务配置；
2. 进入“任务配置 → 4 批量启动（同一配置 → 多个账号）”，选择配置后直接回车
   选择全部已登录账号（也可以输入 `1,3,5`）；
3. 程序会逐个账号确认地址/实名购买人，**每配置完一个就立即在后台启动**，
   不会等全部账号配置完才开始；
4. 回到主菜单，选择“6 运行中的任务”查看所有账号的实时进度、订单号、
   支付链接，停止指定任务或全部任务。

也可以先“1 选择配置并启动（单个账号）”，完成后继续启动其他账号；任务不会
因为返回菜单而中断。抢到后终端会响铃，若配置了 Server酱³ 会自动推送订单号
和支付链接；无图形界面下不会尝试打开浏览器，支付链接会直接打印在终端和
任务详情里。

## WebUI（浏览器管理）

WebUI 随主程序提供，无需安装额外的 Web 框架或单独启动服务。进入
**“设置 → 9 WebUI 开关与设置”**：

1. 先设置至少 8 位的访问密码（明文不会写入磁盘）；
2. 按需设置监听地址和端口，默认是 `127.0.0.1:8765`；
3. 选择“启用/关闭”。启用后立即生效，并会在以后启动主程序时自动开启；
4. 浏览器打开终端显示的地址，输入访问密码即可登录。

仅本机访问时保持 `127.0.0.1`。需要局域网访问时可监听 `0.0.0.0`，然后使用
`http://电脑局域网IP:端口`；系统防火墙可能需要允许该端口。监听非本机地址会
扩大账号和订单操作的风险，**务必使用独立强密码，并只在可信网络中使用**。内置
服务是 HTTP，不建议直接暴露到公网；确有公网需求时，应自行配置 HTTPS 反向代理、
访问控制和防火墙。

WebUI 与 TUI 共用账号文件、全局设置、任务配置和后台任务列表，可完成：

- 短信/密码登录、登录状态检查、账号删除与清空；
- 实名购买人和收货地址的查询、新增、修改、删除；
- 商品查询、SKU/门店/场次/答题/通知配置、任务配置保存与删除；
- 单账号和多账号启动、实时进度、日志、订单号/支付链接、停止与清理任务；
- 测试拉题、代理、Server酱³ 和提示音；
- DeepSeek、默认抢票参数、支付方式、启动模式及 WebUI 自身设置。

从 WebUI 启动的任务始终进入当前进程的后台任务管理器；WebUI 运行期间，从 TUI
启动的新任务也进入同一列表，双方都能查看和停止。WebUI 未运行时的图形模式仍保留
独立终端窗口。退出主程序会同时关闭 WebUI，并按原有退出流程停止后台任务。

访问密码使用 PBKDF2-HMAC-SHA256 哈希保存在 `config.json`，登录会话只保存在
内存中；修改密码或重启 WebUI 后，所有浏览器会话都需要重新登录。接口另有
HttpOnly/SameSite Cookie、CSRF、同源请求及登录频率限制。配置文件仍包含其他
密钥，不能分享或提交。

## Windows EXE 打包

在 **Windows** 上打开命令提示符，进入项目根目录后运行：

```bat
build_windows.bat
```

脚本会安装打包所需依赖，并生成单文件控制台程序
`dist\QigumiGrabber.exe`。该程序保留终端界面；默认自动选择启动模式，
也可以在 Windows 上使用 `--headless` 在当前窗口并发运行多个任务。
`accounts/`、`task_configs/` 和 `config.json` 会创建在 exe 同级目录，
升级 exe 时请保留这些目录和文件。

也可在 GitHub Actions 的 **Build and release executables** 工作流中手动运行
构建，随后从该次运行的 Artifacts 下载对应平台程序。PyInstaller 不能从
macOS/Linux 可靠地交叉编译 Windows exe，因此 Windows 本机构建或该工作流是
生成 Windows 版本的推荐方式。

程序会进入终端菜单。图形界面模式下创建任务时会尝试打开新的终端窗口显示
抢购进度（macOS 使用系统 Terminal，Linux 依次尝试
`x-terminal-emulator`/`gnome-terminal`/`konsole`/`xterm` 等）；没有图形
终端时自动改为当前窗口后台多任务。无图形界面模式完全不依赖任何 GUI 程序。

## Linux 打包与部署

在 **Linux** 上进入项目根目录后运行：

```bash
chmod +x build_linux.sh
./build_linux.sh
```

构建机需要 `python3-venv` 和 `binutils`（PyInstaller 需要 `objdump`）。Ubuntu/Debian
可先执行：

```bash
sudo apt-get update && sudo apt-get install -y python3-venv binutils
```

脚本会安装依赖并生成单文件控制台程序 `dist/QigumiGrabber-linux`，拷到任意
Linux 机器即可运行（目标机器不需要安装 Python）：

```bash
./QigumiGrabber-linux --headless
```

部署后建议先运行一次不联网自检，确认抢票引擎、后台多任务、停止逻辑和 WebUI 正常：

```bash
./QigumiGrabber-linux --self-test
```

自检不会登录、不会请求奇谷米/DeepSeek/Server酱，也不会打开浏览器；它会在本机临时端口验证 WebUI 登录和静态资源。最后输出 `SELF-TEST OK` 即表示当前环境可以正常启动任务。

`accounts/`、`task_configs/` 和 `config.json` 会创建在可执行文件同级目录。
也可以直接从源码运行（需要 Python 3.9+）：

```bash
./run_linux.sh --headless
```

GitHub Actions 的 **Build and release executables** 工作流同样会在
`ubuntu-latest` 上构建 `QigumiGrabber-linux` 并上传 Artifact。PyInstaller
必须在目标平台上运行，不能在 macOS 上直接交叉编译 Linux 可执行文件；
没有本地 Linux 环境时，请使用该工作流或 Linux 机器执行 `build_linux.sh`。

## 第一次使用

1. 启动程序后进入“账号管理”。
2. 选择“注册/登录（短信验证码）”，填写手机号、区号和模拟设备类型，发送并输入短信验证码。
3. 回到账号管理检查登录状态；需要时可以维护实名购买人和收货地址。
4. 进入“任务配置”→“新建任务配置”，无需选择账号，直接粘贴商品分享链接或输入 `goods_id`。
5. 选择 SKU、购买数量，并按商品类型填写所有账号共用的场馆、场次或门店。程序会自动读取商品详情中的开售时间；需要时可手动覆盖。
6. 商品需要答题时，选择开售前或开售后答题，并设置本地答题材料 `txt` 文件的位置。DeepSeek Key 只需在“设置”中保存一次。
7. 设置代理、支付宝支付页和抢到提醒后，保存任务配置文件。
8. 之后启动任务先选择配置文件和账号，再单独选择该账号的地址、实名购买人及核销手机号；系统会先根据该账号判断是否真的需要答题，只有需要时才读取材料。
9. Server酱³ 是全局通知：设置全局 SendKey 后，任一成功任务都会自动推送。抢购成功后程序也会显示订单号和支付链接；如金额大于 0，请按平台要求及时完成支付。支付宝有时只返回 App 内支付指令（`js://wappay(...)`），此时网页端无法生成可用链接，程序会明确提示你到奇谷米 App → 我的订单 → 待付款（或支付宝 App 的账单/待付款）中完成支付，而不会给出打不开的假链接。

## 测试拉题

主菜单的“测试拉题（按商品 ID 直接拉取）”可在选择已登录账号后，输入商品分享链接或 `goods_id`，直接请求 `answerList` 并展示题干、选项和对应 ID。它不读取商品详情，也不检查商品当前的答题开关或答题时机；该功能只查看题目，绝不会提交答案或创建订单。

## 设置说明

主菜单的“设置”可维护：

- DeepSeek API Key、Base URL 和模型；
- 默认刷新/下单延迟、最大重试次数、答题完成时间（默认 6 秒，每次答题含重试均补齐至该用时才提交）和最大答题次数（默认 3 次，0=无限）；
- 默认支付方式；
- 巨量代理提取链接；
- Server酱³ SendKey；
- 启动界面模式（自动 / 图形界面 / 无图形界面）；
- WebUI 开关、访问密码、监听地址和端口。

这些内容会写入本地 `config.json`。配置文件包含密钥，已被 `.gitignore` 排除，绝不能提交或发给他人。也可以通过环境变量 `QIGUMI_GRABBER_CONFIG` 指定一个单独的配置文件路径。

自动答题会把任务配置所指向的材料发送到配置的模型服务，请不要放入不应外传的个人信息、证件信息或未获授权的内容。代理和 Server酱³ 都是可选功能；未配置 Server酱³ 时不会发送手机通知。

如需 Windows TTS 或音频提示，可在虚拟环境中额外安装：

```bash
python -m pip install pywin32 playsound3
```

## 本地数据与安全

账号登录后，程序会生成 `accounts/` 下的账号环境 JSON，里面可能包含手机号、设备标识、用户信息和登录 Token；不要上传、截图或共享这些文件。任务配置保存在 `task_configs/`，其中包含商品、票档和答题材料路径，但不保存账号私有的地址、实名购买人或手机号；临时运行参数不再包含 DeepSeek Key 或答题材料正文。

## 常见问题

### `ModuleNotFoundError: No module named 'qigumi_grabber'`

请确认克隆目录名是 `qigumi_grabber`，并在该目录的父目录运行 `python -m qigumi_grabber`，不要在包目录内部运行同一条模块命令。

### `Crypto` 或 `rich` 导入失败

确认虚拟环境已激活，然后重新执行：

```bash
python -m pip install -r qigumi_grabber/requirements.txt
```

### 登录或商品查询失败

先检查网络、手机号/区号、短信验证码和账号登录状态。奇谷米接口、设备风控和商品状态都可能变化；网络异常时不要反复提交敏感信息。

### 自动抢购窗口没有打开

如果当前是 SSH 或没有图形环境，这是预期行为：程序会自动使用无图形界面
模式，任务在后台线程继续运行，请回到主菜单选择“6 运行中的任务”查看进度。
也可以显式使用 `python -m qigumi_grabber --headless`。如果本机有桌面但仍
无法打开新终端，程序会自动回退到后台多任务模式，并打印可手动执行的命令。

### 不使用 DeepSeek 可以吗？

可以。无需答题的商品不需要配置 DeepSeek；需要答题的商品如果不提供有效 Key 和材料，任务会在答题阶段失败。

## 验证源码

不发起登录、下单或外部 API 请求的基础检查：

```bash
python -m compileall -q qigumi_grabber
python -m unittest qigumi_grabber.test_webui -v
python -m qigumi_grabber --self-test
```

单元测试和自检使用临时目录及本机临时端口，不会修改正式账号或配置。

真实登录、商品查询、DeepSeek、代理和通知测试会访问外部服务，请在确认账号、网络和平台规则后再进行。

## 贡献

合理贡献都接受。请确保功能已通过测试，并考虑实际使用。
合理使用AI Agent，禁止AI拉屎式贡献（指没有实际作用，甚至极其离谱的贡献）

不接受以下类型：

1.对服务端进行渗透测试，网络攻击，高并发请求，破坏性请求

2.自动支付等涉及资金交易流程的功能

3.刷抢优惠，批量抢购，批量注册等黑灰产功能

4.获取未授权数据，无视平台限制发起请求

## Star History

[![Star History Chart](https://api.star-history.com/svg?repos=miaowuawa/Gugugaga&type=Date)](https://www.star-history.com/#miaowuawa/Gugugaga&Date)
