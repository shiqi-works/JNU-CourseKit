# JNU-CourseKit · 暨大选课助手

面向暨南大学本科生的非官方 Windows 工具，支持排课、时间冲突检查、备选班安排和选课结果核对。请按学校公布的开放时间使用本人账号，核对后再决定是否提交。

## [下载 Windows 免安装版 · JNU-CourseKit.exe](https://github.com/shiqi-works/JNU-CourseKit/releases/latest/download/JNU-CourseKit.exe)

适用于 **Windows x64**。只需下载这一个 EXE，电脑上有 Edge 或 Chrome 即可。无需安装 Python、Node.js 或配置环境变量。

1. 双击 **JNU-CourseKit.exe**，等待工作台自动打开。使用期间可最小化启动窗口，退出时在启动窗口按 Ctrl+C。
2. 首次使用时课表为空。点 **打开学校登录窗口**，只在学校页面填写账号和密码。看到本科选课页后，**保留学校窗口，按 Alt + Tab 切回工作台**，点 **我已登录，验证账号**。
3. 核对姓名和校区，点 **读取课程和已选记录**。如果只想先看看操作，点 **看排课图解**，无需登录。

**误关了学校网页？** 点 [**重新打开学校页并检测**](Checks/SchoolClosed.png) 或 **重新检测**。助手会检查自己的专用浏览器，学校页已关闭时会补开一次。学校仍认可上次登录时可直接恢复，否则请在学校窗口登录。自行在日常浏览器打开的网页不会被助手识别。

若工作台没有自动打开，复制启动窗口里显示的本机地址到 Edge 或 Chrome。程序未做数字签名，Windows 可能提示未知发布者。请核对[发布页](https://github.com/shiqi-works/JNU-CourseKit/releases/latest)中的文件名和 SHA-256，不要关闭系统防护。

EXE 版把方案、课程缓存和专用浏览器资料保存在当前用户的 `%LOCALAPPDATA%\JNU-CourseKit`。更新前先退出旧版，再打开新版 EXE。源码版和 EXE 版的数据相互独立，切换版本时请先核对官网选课结果，避免重复提交。分享时只发送下载链接或 EXE。

[学校选课系统](https://jwxk.jnu.edu.cn/) · [教务通知](https://jwc.jnu.edu.cn/6765/list.htm)

## 从源码运行（仅开发或自行修改时需要）

已下载 EXE 的同学可跳过本节。要查看或修改源码，可在项目首页点击 **Code → Download ZIP**。

1. 解压 ZIP，打开包含 `Start.cmd` 的文件夹。
2. 准备好 Python 和 Microsoft Edge。项目在 Windows、Python 3.14.5 下测试过。运行 `python --version` 可检查 Python 是否可用。
3. 在这个文件夹的地址栏输入 `powershell` 并按回车，粘贴以下命令安装依赖。安装位置是项目内的 `_deps` 目录。

```powershell
$python = 'D:\scoop\apps\python\3.14.5\python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
& $python -m pip install -r requirements.txt --target .\_deps
```

安装完成后双击 `Start.cmd`。如果只想了解怎么排课，在首页点「看排课图解」即可。仓库不含个人浏览器资料、课程目录、已选记录或登录状态。

## 打开工作台

双击 **JNU-CourseKit.exe**，使用源码版时双击 **Start.cmd**。使用期间保持启动窗口打开，退出时在启动窗口按 Ctrl+C。

**未登录时课表为空。** 想先学怎么操作，点首页的「看排课图解」。8 张图用虚构课程演示如何选老师、加备选、解决撞课、做彩排。点击橙框或「下一步」翻页。关闭图解后，原来的方案保持不变。

[新版首页](Checks/Welcome.png) · [登录后验证](Checks/LoginOpened.png) · [读取本人课程](Checks/Verified.png) · [完成引导](Checks/Scanned.png)

## 再次启动

再次启动时，工作台会[自动检查登录状态](Checks/Restoring.png)。如果之前的专用 Edge 仍在运行，工作台会尝试连接原来的窗口。如果它已关闭，工作台会用原来的专用浏览器资料打开学校入口。首次升级请先关闭旧版独立学校窗口和旧工作台，在原启动窗口按 Ctrl+C 再启动。以后无需特意关闭学校窗口。

- 学校核验通过后，已有匹配账号及校区的课程目录就直接进入排课。没有匹配目录时，核对姓名和校区后点 **读取课程和已选记录**。工作台不会自动选课、退课或同步新课。
- 若看到[暂时无法确认登录状态](Checks/RestoreUnavailable.png)，请检查网络和专用窗口，等页面加载完再点 **重新检测**。出现多个学校标签页时只保留需要使用的选课页。网络超时、身份无法确认或服务异常时，旧课表保持隐藏。
- 学校显示登录表单或明确要求重新认证时，请在学校窗口操作。专用浏览器独立于日常 Edge。工作台不会另存账号密码或把登录凭据写入方案文件。关闭浏览器后能否免登录，取决于学校是否仍认可专用浏览器保留的登录状态。
- 首次使用没有专用浏览器记录时，工作台保持空白课表，按下方步骤登录。

## 新学期第一次使用

1. 按[学校的校区开放时间](https://jwc.jnu.edu.cn/2026/1221/c6765a869420/page.htm)点 **打开学校登录窗口**。在新开的学校窗口中自行登录，进入选课页面后，保留该窗口。账号和密码只填在学校页面。
2. 按 **Alt + Tab** 切回工作台，点 **我已登录，验证账号**。核对姓名和校区。若误关学校页，点 **重新检测**，在补开的学校窗口确认登录状态。
3. 点 **读取课程和已选记录**。这一步一起读取课程目录、已选课和预选志愿。等到出现数量汇总，点 **开始排课**。不会自动提交。
4. 进入工作台后，确认已选课与官网一致。只有当前可查批次能同步。已选为空时，课表可能仍然为空，此时左侧课程库可以搜索。去「设置」填本人本学期的**总学分上限**，包括已选课。留空会跳过本地额度检查。
5. 在左侧搜课名，点老师旁的 **+首选**。同一门课的其他班点 **备**，最多两个。P1 最优先，其次是 P2、P3。在右侧展开课程后可以调整顺序或移除冲突班。还想看示例时，在「设置」里点「看排课图解」。
6. 打开「指挥室」先点 **离线彩排**。核对任课老师、教学班、实验班、志愿顺序及时间。缺少资格、实验班绑定、校区、主辅修或课型等关键信息时，请回官网办理。
7. 确实要提交时再点 **核对并提交**，或从右边的下拉菜单选择「确认后定时提交」。弹窗内再次确认才发起真实申请。只想练习就取消。

后续更新可以用「设置 → 更新教务目录」，其中全校选修课可按关键词补充。更新后，在「指挥室」重新「同步已选与志愿」。从「设置 → 导入方案」可以读入原 CourseGY 单个方案 JSON，另外导入的课程目录仅供规划。

**定时使用本机时间。** 提前同步 Windows 时钟。在最早一门主选课的开放时间唤起队列，每个班只在自己的时间窗内处理。若时间相差较大，请分方案安排。保持电脑唤醒、网络和工作台在线。点击停止、关闭或刷新页面会中断当前队列，已送出的请求无法撤销。

## 学校认证页打不开

「打开学校登录窗口」优先使用独立的 Microsoft Edge 窗口。未找到 Edge 时会尝试 Cent Browser 或 Chrome。工作台本身可能仍在 Chrome 中显示，不影响学校登录。更新后请先关闭旧工作台及其学校窗口，在启动窗口按 Ctrl+C 停止服务，再打开新版。

若在登录框出现前遇到 **502 Bad Gateway**，保留学校窗口和工作台即可。[工作台会显示重试次数和倒计时](Checks/Gateway.png)。确认仍然是同一个 502 错误页后，程序会在原标签页从[学校选课入口](https://jwxk.jnu.edu.cn/)重新进入。第一次等 5 秒，接着等 10、20、40 秒，此后每次等 60 秒。只要仍是可识别的 502，就继续尝试。无需手动刷新，也不要复制报错页面里的临时链接。

出现登录框后自动停止，请按[本人校区开放时间](https://jwc.jnu.edu.cn/2026/1221/c6765a869420/page.htm)自行登录。遇到 503、504、验证码、其他表单、多个学校标签页或无法确认的页面，程序不会自动重试。重试时只在本机判断页面类型，不读取表单内容，不改变系统网络设置。进入选课系统后会向学校核验本人身份，不会自动提交课程。

随时点 **停止重试**，或关闭学校窗口、关闭全部工作台窗口。已经发出的请求无法撤回。要重新开始，点 **继续检测学校窗口**。

若到开放时间仍打不开，可在普通浏览器里访问同一选课入口，或换用手机热点对照。多种网络均失败时，向[学校网络与教育技术中心](https://netc.jnu.edu.cn/)反馈出错时间、错误代码和页面底部的网关名称。请遮挡地址栏里的临时参数。
 
## 怎样读结果

- **已核实选中** 需要正选结果与目标教学班以及实验班匹配。**志愿已登记** 仅表示预选记录存在，后续仍要查看学校筛选结果。
- **已拒绝** 会说明满员、冲突、学分、会话、限流等原因。只有明确满员才会改试同组下一班。已核实成功后本机不会在同一批次再次提交该课程。若本人后来在官网退课并想重选，请在官网办理。
- **待核验** 时别反复点击提交。在指挥室点「只读复查」，并查看官网。断网、停止和重启均保留本地记录。只有发出至少一分钟后完整复查仍未命中，且本人已在官网确认没有选中、没有登记，才可在复查后的两分钟内手动解除。解除本身不会发起选课。查询失败或实验班不一致不开放解除。
- 余量监测需要手动开启，出现空位只提醒。查询缺失或未返回完整人数时暂停提醒。不会自动退课、抢占其他账号或循环补发。
- 目录变更后，旧方案中缺失的班号会单独留存，缺少首选时不会擅自提升备选。可导出旧方案，在补全目录后导入。界面提示的 previous 文件是本地方案备份。

## 本地环境和数据

只有源码版的 Start.cmd 才会查找本机 Python，优先使用 D 盘 Scoop 安装的 Python 3.14.5，找不到时调用 PATH 中的 python。源码版更换电脑或解释器版本后，请按源码运行步骤重新安装依赖。

`.browser_profile_edge`、`.browser_profile`、`.ui_app_profile`、`courses_catalog.json`、`selectable_courses.txt`、`workbench_state*.json`、`enrollment.sqlite3*` 可能含本人登录状态、课表或结果记录。请妥善保管，不要打包分享整个使用过的目录。保留待核验数据库，勿在运行中移动目录。

## 实现与复查

使用 [CourseGY](https://github.com/appppples/CourseGY/tree/3121b2a60e75652a9c5d819c3c776c2a51d4b7c8) 的工作台、排课引擎与交互登录适配。参考 [JNU-course-grab](https://github.com/Hirmannye/JNU-course-grab/tree/747a09f81b762366038c502956ab527f2f79324b) 的目录核验、结果回查和重启保护，用 Python 统一执行队列。上游代码及图标分别参见原项目、[JNU-course-grab 许可](JNU_LICENSE.txt) 和 [Lucide 许可](web/LICENSE-lucide.txt)。

- [fusion.py](fusion.py) 按组串行，提交前写入 SQLite，受理后按批次集中回查。等待过程中可复验身份，批次开放前不发送选课申请。
- [plan_guard.py](plan_guard.py)、[scanner.py](scanner.py)、[verification.py](verification.py) 对照目录、时间、考试、资格、教学班号和实验班号。缺页、异常响应和无法识别的记录不能作为成功依据。
- [离线测时原始值](Checks/Timing.json) 每行四列依次为从进入执行函数到第一、二、三份模拟表单开始发送，以及全部回查完成的毫秒数。一次预热后交替运行 20 对，每次模拟请求耗时 80 ms，三门同批已开放课程，队列首次查询成功。含本机调度和持久化耗时，未计登录、界面、网络波动或真实教务排队。不能用来估计实际选中率。
- [Python 测试](tests/) 与 [前端测试](test_frontend.mjs) 使用虚构数据。另在本机 Edge 做了双确认、取消、满员切换、正式已选与志愿登记分离、页面重载及不同窗口尺寸检查。浏览器测试隔离了真实网络。真实目录用例因未登录跳过，正式接口兼容性仍待本人登录后核对。

在本目录的 PowerShell 可复跑主要检查。浏览器测试另需能被 Node 解析到的 playwright 和本机 Edge。

```powershell
$env:PYTHONPATH = (Resolve-Path .\_deps).Path
python -B -m unittest discover -s . -v
node --test test_scheduler.mjs test_frontend.mjs
python -I -B tests\check_start.py
node tests\edge_restore.cjs
node tests\edge_retry.cjs
node tests\ui_offline.cjs
node tests\ui_confirm.cjs
```

如需复跑与 CourseGY 的离线测时，可另行下载上方所列版本，在本仓库根目录运行 `python -I -B tests\compare_local.py ..\CourseGY`，末尾参数改为本机的 CourseGY 源码目录。

## 自行构建 Windows EXE

开发者可在 Windows x64 上使用 64 位 Python 3.14 和干净的源码目录构建。构建产物位于 `dist\JNU-CourseKit.exe`。运行 `JNU-CourseKit.exe --licenses` 可查看随包附带的第三方声明。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller==6.22.3
.\.venv\Scripts\python.exe -I -B tools\build_windows.py
```
