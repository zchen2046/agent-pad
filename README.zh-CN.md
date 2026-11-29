# Agent Pad

**在局域网里用一台旧 iPad(或任何浏览器),批准 Claude Code 的权限请求,还能打字、听写回话。**

[English](README.md) | 简体中文

[![CI](https://github.com/zchen2046/agent-pad/actions/workflows/ci.yml/badge.svg)](https://github.com/zchen2046/agent-pad/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

Agent Pad 把闲置的平板变成 [Claude Code](https://code.claude.com)(以及实验性的 [TRAE](https://docs.trae.ai/ide/hook-configuration-reference))的小看板和遥控器:屏幕颜色随 Claude 的状态变化,显示它想执行的命令,提供大块的 **批准 / 拒绝 / 停止 / 继续** 按钮,还有一个可以打字(或听写)的回复框。

它是为 **iPad 4(iOS 10.3.3)** 做的——这种设备已经装不了现代 App,所以页面是纯 ES5 + `XMLHttpRequest`(约 16 KB,无框架),服务端是只用 Python 标准库的单文件。一切都在你的局域网内:没有云、不用账号、不依赖推送服务。

| 等待批准 | Claude 已回复 |
|---|---|
| ![批准界面](docs/approval.zh-CN.png) | ![完成界面](docs/done.png) |

> 第二张截图为英文界面。页面会按设备语言自动选择中文或英文,也可以在地址后加 `?lang=zh` 强制指定。

## 功能

- **实时状态**——灰色空闲、蓝色工作中、橙色等待批准、绿色已完成、红色出错/超时。显示项目名和 Claude 最近的输出。
- **远程批准/拒绝**——`PermissionRequest` hook 会一直阻塞,直到你点按钮。每个请求有唯一 ID,过期或重复的点击不会产生任何效果(HTTP 409)。
- **回话**——打字,或用键盘的听写键。文字会按当时最合适的方式送达:作为拒绝理由、作为一轮结束后的下一条指令、或排队等 Claude 下一次工具调用。
- **不会卡死 Claude Code**——服务没开、令牌错、或超时没人回应,hook 都会回退到 Claude Code 自带的终端确认(你也可以设成直接拒绝)。
- **仅限局域网**——所有接口都要令牌;而且来源不在私有地址段的客户端,在检查令牌之前就会被拒绝。
- **零依赖**——Python 3.9+ 标准库。界面支持中文和英文,按设备语言选择。
- **审计日志**——每次请求、决定、超时和留言都写入日志文件。

## 工作原理

```
Claude Code ──hook──> hook.py ──HTTP──> server.py <──2 s polling── iPad (pad.html)
                         ▲                  │
                         └── allow / deny ──┘   (the hook blocks until a button is pressed)
```

Claude Code 在下列事件上调用 `hook.py`,它把事件 JSON 转给服务端,再把答案按 Claude Code 要求的格式打印回去。(TRAE 用 `trae_hook.py`,并用 `PreToolUse` 代替 `PermissionRequest`——见[接入 TRAE](#接入-trae实验性)。)

| 事件 | Agent Pad 的处理 |
|---|---|
| `PermissionRequest` | 在 iPad 上显示请求,**阻塞**直到你点批准/拒绝/停止(或超时),然后返回 `allow` / `deny` |
| `Stop` | 标记这一轮已完成,显示 Claude 最后的回复,可选地留一个短暂的"继续"窗口 |
| `UserPromptSubmit`、`PostToolUse` | 标记会话为工作中;把排队的留言作为附加上下文送达 |
| `Notification` | 显示通知文字(它本身不能做决定) |

## 快速开始

**要求:** Python 3.9+、支持 hooks 的 Claude Code、同一网络里一台带浏览器的设备。

**1. 启动服务**

```bash
git clone https://github.com/zchen2046/agent-pad.git
cd agent-pad
python3 server.py
```

首次启动会生成访问令牌(存在 `~/.agentpad/token`,权限 600),并打印要打开的地址:

```
Open on your iPad: http://192.168.1.20:8765/?token=...
```

**2. 在 iPad 上打开这个地址。** 可以"添加到主屏幕"全屏使用。iPad 上请设置 *设置 → 显示与亮度 → 自动锁定 → 永不*,并保持充电(iOS 10 没有 Wake Lock 接口)。

**3. 连接 Claude Code。** 先只对单个会话试用,不动你的全局配置:复制一份 `settings.example.json`,把里面的 `/path/to/agent-pad` 换成真实路径,然后:

```bash
claude --settings /path/to/your-copy-of/settings.example.json
```

让 Claude 做一件需要权限的事。几秒内 iPad 会变橙。点 **批准**,终端里就不会再弹确认框。

想长期使用,把 `hooks` 部分**合并**进 `~/.claude/settings.json`(所有项目)或 `.claude/settings.json`(单个项目)。**是合并,不要覆盖**——保留你原有的设置。

手边没有 Claude Code 会话?可以模拟一个请求:

```bash
echo '{"session_id":"t1","cwd":"/tmp/demo","hook_event_name":"PermissionRequest","tool_name":"Bash","tool_input":{"command":"rm -rf build/"}}' | python3 hook.py
```

iPad 会变橙,点批准后这条命令会打印出 `allow` 的决定。

## 接入 TRAE(实验性)

TRAE 没有 `PermissionRequest` 事件。它的 hook 体系([官方参考](https://docs.trae.ai/ide/hook-configuration-reference))通过 `PreToolUse` 拦截工具调用,输出字段也和 Claude Code 不同——所以 TRAE 用单独的入口 **`trae_hook.py`**。两种 agent 可以共用一个服务端;面板上会标出请求来自哪个 agent(例如 `Trae · 项目: my-app`)。

1. **启动服务**,和上面一样。
2. **添加 hooks。** 把 `hooks.trae.example.json` 合并进 TRAE 的 `hooks.json`(把 `/path/to/agent-pad` 换成真实路径)。按 TRAE 文档,全局配置在 `~/.trae/hooks.json`(Windows:`%userprofile%/.trae/hooks.json`),项目级配置在 `<项目>/.trae/hooks.json`;国内版(TRAE CN)用 `~/.trae-cn/hooks.json`。也可以在"设置 → Hooks"里直接打开这个文件。**是合并,不要覆盖。**
3. **在 iPad 上打开面板**,和平时一样。

需要知道:

- 示例只在 `"matcher": "RunCommand"`(终端命令)时找你批准。改成 `"RunCommand|Write|Edit"` 可以把写文件也纳入,`".*"` 则是所有工具。与 Claude Code 的 `PermissionRequest`(只在需要权限时触发)不同,`PreToolUse` 在**每一次**命中的调用上都会触发——matcher 越宽,被打断得越多。
- 不要用 TRAE 的"导入 Claude Code 的 hooks"开关来复用 Claude 的配置:TRAE 文档提醒同名事件的输入输出字段可能不同,而且两边都启用时 TRAE 会合并执行。
- 超时:服务端 `AGENTPAD_PERM_TIMEOUT`(120)< `AGENTPAD_TRAE_PERM_MAX`(125)≤ `hooks.json` 里的 `timeout`(130)。TRAE 的默认 hook 超时只有 30 秒,所以请保留示例里显式写的 timeout。示例的 Stop 组设了 `"loop_limit": 8`(TRAE 默认是 5)。
- 如果 hook 连不上 `127.0.0.1:8765`(例如在沙箱里运行),请给 hook 设置对应的 `AGENTPAD_URL`。

两种 agent 的区别:

| | Claude Code | TRAE |
|---|---|---|
| 审批事件 | `PermissionRequest`(仅在需要权限时) | `PreToolUse`(每次命中的工具调用) |
| 批准 | `decision.behavior = allow` | `permissionDecision = allow` |
| 拒绝 | `behavior = deny` + message | `permissionDecision = deny` + `permissionDecisionReason` |
| 停止 | `deny` + `interrupt: true` | `{"continue": false, "stopReason": …}` |
| 排队留言 | `additionalContext` | 同(`UserPromptSubmit` / `PostToolUse`) |
| 继续 | Stop hook `decision: block` | 同 |
| 终端工具名 | `Bash` | `RunCommand` |

**状态:** 按 TRAE 官方 hook 参考实现,并有模拟测试覆盖,但**尚未在真实 TRAE 会话中验证**。欢迎反馈。

## 四个按钮的真实语义

| 按钮 | 什么时候可点 | 效果 |
|---|---|---|
| **批准** | 有待批准请求 | hook 返回 `allow`,终端不再弹确认 |
| **拒绝** | 有待批准请求 | hook 返回 `deny` 加说明,Claude 知道被拒,可能换个办法 |
| **停止** | 有待批准请求 | `deny` 加 `interrupt: true`——拒绝并结束这一轮 |
| **继续** | 仅在 Claude 结束一轮后的短暂窗口内 | Stop hook 返回 `decision: "block"` 和理由,Claude 接着干 |

下面两条限制来自 Claude Code hook 机制本身,不是 bug:

- **「停止」不能打断正在干活的 Claude。** hook 只能在权限请求这个时刻插手。没有待批准请求时,该按钮是灰的。
- **「继续」靠让 Stop hook 一直不返回。** 一轮结束后服务端留一个窗口(`AGENTPAD_STOP_WAIT`,默认 30 秒),这期间 Claude Code 会停在那个 hook 上。如果你更常在终端里直接输入,把它设成 `0`。Claude Code 对连续的 Stop-block 也有上限(官方文档写的是 8 次)。

## 文字留言

顶部的输入框,其发送按钮会随 Claude 的状态改变作用:

| Claude 当时 | 按钮 | 文字怎么送达 |
|---|---|---|
| 等你批准 | **拒绝并说明** | 拒绝该请求;你的话就是 Claude 看到的拒绝理由 |
| 在"继续"窗口内 | **发送并继续** | 你的话成为 Claude 的下一条指令 |
| 干活中或空闲 | **发送(排队)** | 排队(每个会话最多 5 条);在下一次工具调用后、本轮结束时立即、或你下次提问时,作为附加上下文送达 |

Claude 完全空闲时没有任何 hook 在运行,什么都推不进去——留言只能等下一个 hook。(想随时都能送达,需要类似 `tmux send-keys` 的办法,本项目未实现。)
如果你打字期间状态变了,服务端会拒绝这次过期的发送(409),并**保留你输入的文字**,你再点一次即可。

语音:iOS 10 的 Safari 没有网页语音接口,请用 **iPad 键盘上的听写(麦克风)键**。需要联网,尚未在真机上验证。

## 配置

启动 `server.py` 时设置的环境变量:

| 变量 | 默认值 | 含义 |
|---|---|---|
| `AGENTPAD_PORT` | `8765` | 端口 |
| `AGENTPAD_HOST` | `0.0.0.0` | 监听地址(`127.0.0.1` = 只限本机) |
| `AGENTPAD_TOKEN` | 自动生成 | 访问令牌(否则读取/写入 `<DATA_DIR>/token`) |
| `AGENTPAD_DATA_DIR` | `~/.agentpad` | 令牌与日志位置 |
| `AGENTPAD_ALLOW_NETS` | 空 | 额外放行的客户端网段,逗号分隔 CIDR(如 Tailscale 用 `100.64.0.0/10`) |
| `AGENTPAD_PERM_TIMEOUT` | `120` | 等待权限请求答复的秒数 |
| `AGENTPAD_TIMEOUT_ACTION` | `terminal` | 超时行为:`terminal` = 回退到终端确认,`deny` = 直接拒绝 |
| `AGENTPAD_STOP_WAIT` | `30` | "继续"窗口保持的秒数;`0` = 关闭 |
| `AGENTPAD_CONTINUE_REASON` | `Please continue.` | 不带文字点"继续"时告诉 Claude 的话 |

`hook.py` 读取 `AGENTPAD_URL`(默认 `http://127.0.0.1:8765`)、`AGENTPAD_TOKEN`(否则读 `~/.agentpad/token`)和 `AGENTPAD_AGENT`(面板上显示的名字,默认 `Claude Code`;`trae_hook.py` 默认 `Trae`)。页面地址后加 `?lang=en` 或 `?lang=zh` 可强制界面语言。

### 超时的大小关系

```
server AGENTPAD_PERM_TIMEOUT (120)  <  hook.py AGENTPAD_PERM_MAX (125)  <  "timeout" for the hook in settings.json (130)
```

调大第一项时,后两项也要跟着调大(Stop 同理:`AGENTPAD_STOP_MAX` 60 < settings 里的 65,所以窗口要小于 55 秒)。示例 settings 已按默认值配好。

### 为什么不会卡死 Claude Code

- 服务没开、不通或令牌错 → hook 静默地以状态 0 退出 → Claude Code 照常弹出终端确认。
- 超时 → 默认同样回退(`terminal`);设 `AGENTPAD_TIMEOUT_ACTION=deny` 则拒绝。
- hook 进程被杀(你在终端按了 Esc)→ 服务端约 1 秒内发现连接已关闭并撤销请求,iPad 上不会留下"幽灵请求"。
- `AskUserQuestion` 一律交还终端——远程批准它会跳过它自己的选项界面。

## 安全模型

使用前请读完这一节。

- **刻意使用明文 HTTP。** iOS 10 的 TLS 无法和现代服务端握手。同一网段里的任何人都能看到流量,**包括令牌**。只在你信任的网络(家里或私人办公室)里用,不要用在共享或公共 Wi-Fi,也不要把端口映射到公网。
- **所有接口(包括页面本身)都要令牌。** 缺失或错误返回 401,比较用常量时间。它防的是随手的或无意的访问,防不了能嗅探你网络的人。
- **来源过滤。** 只服务回环、私有(10/8、172.16/12、192.168/16、IPv6 ULA)和链路本地地址的客户端;其他来源在看令牌之前就返回 403 并记日志。这能防住误开的端口映射,但**防不了你局域网内的恶意设备**。
- **令牌泄露意味着什么。** 拿到令牌的人可以批准或拒绝 Claude Code 的工具调用——也就是以你的身份执行命令——还能给 Claude 发指令。请把这个地址当密码对待:别把它发进截图或聊天;想更换令牌,删掉 `~/.agentpad/token` 再重启。
- 每个请求都有唯一 ID,所以迟到或重复的点击绝不会批准另一个请求。
- 日志(`~/.agentpad/agentpad.log`)记录请求、决定、超时、被拒绝的客户端,以及留言的前 120 个字符——绝不记录令牌。

发现漏洞?请看 [SECURITY.md](SECURITY.md)。

## 兼容性与现状

- 作者用 **iPad 4、iOS 10.3.3(Safari)** 和 macOS 上的 **Claude Code 2.1.97** 构建并测试。测试套件也在 CI 里的 Linux 上运行。Windows 未测试。
- iPad 键盘听写**尚未在真机上验证**。
- TRAE 支持是**实验性**的:尚未在真实 TRAE 会话中验证(见上文)。
- Claude Code 和 TRAE 的 hook 行为可能随版本变化。升级后出问题,请带上你的 Claude Code 版本号提 issue。
- 尚未实现:同时在多个会话间切换(服务端已区分会话;页面显示有待批准请求的会话,否则显示最近活跃的)、选择题的动态按钮、预设指令、提示音、历史页。

## 测试

```bash
python3 test_sim.py
```

它会在随机端口起一个临时服务,像 Claude Code 那样(stdin 传 JSON)驱动真实的 `hook.py`,同时模拟 iPad 的点击。覆盖:认证、批准/拒绝/停止、过期 ID、超时、服务不可用时的回退、hook 断开、继续窗口、三种留言路径、局域网过滤、双语输出,并检查 `pad.html` 不含 ES6+ 语法。

## 同类方案

- Claude Code 自带的 **Remote Control** 加 Claude 手机 App——官方路线;前提是你的手机/平板能运行该 App,并且接受走云端。
- 基于推送通知的工具,如 [claude-remote-approver](https://github.com/yuuichieguchi/claude-remote-approver)(ntfy)、[claude-ntfy-hook](https://github.com/nickknissen/claude-ntfy-hook) 和 [claude-tg](https://github.com/kokhp/claude-tg)(Telegram)。

Agent Pad 的定位:**仅限局域网、不需要账号和云端,并且能在老得跑不了现代 App 的浏览器上运行**——一块常亮的专用状态看板。

## 参与贡献

欢迎提 issue 和 PR,见 [CONTRIBUTING.md](CONTRIBUTING.md)。改了其中一份 README,请同步另一份。

## 许可证

[MIT](LICENSE)

## 免责声明

Agent Pad 是独立的社区项目,与 Anthropic 无任何隶属、认可或赞助关系。“Claude”和“Claude Code”是 Anthropic, PBC 的商标,在此仅用于说明兼容性。
