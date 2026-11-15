# M7 微信／QQ 实时通话：第一批实现

2026-11-15，`2.0.0a27`，分支 `codex/v2-m7`。按用户要求进入下一阶段，首测使用微信测试账号与联系人「方便面」。**M7 尚未完成：当前交付来电通知检测、独立配置、生命周期记录及只读音频清单，没有可接听的实时通话适配器。** M6 的微信真实语音通知自动触发验收仍保留为待办，未因进入 M7 补记通过。

## 本轮实现

- Companion 0.6 保留 QQ／微信的 `call`、`missed_call` 分类持续通知，提供系统分类、持续标志及最多八个公开按钮标题。仍过滤群汇总与普通持续通知，不执行接听按钮或通知动作。其余通知原有事件键保持兼容。
- EventHub 将系统来电分类和来电文案结合识别，区分语音、视频、未知类型与未接／结束／通话中状态。只在普通聊天里提及“来电”不会触发来电识别。未知来电文案保留为 `identity_unknown`。来电不会进入普通文字或语音消息自动回复流程。
- `voice_sessions` 增量表记录设备、通知来源、发现时间、状态和证据标志；不把通知标题当成已核对的联系人，不存通话原音。重复回调与保留通知快照不会重建同一事件或重置已结束状态。
- 状态记录区分发现、作用域、接听中、接通但音频未验证、交谈、结束及异常。接通 UI 不会自动证明上下行；三轮与资源释放也分别记录。当前状态机回归使用离线夹具，**不代表已执行真实接听、三轮对话或挂断**。
- `calls.private.json` 提供独立的账号与指定联系人范围，自动接听默认关闭。现有消息发送权限不改变这一配置；即使配置开启，当前 `AudioBridge` 仍明确返回通话适配器不可用。主动拨号与原音存档未开放。
- 新增有限、只读的 `CallListen`：经原有设备锁、身份与未知动作屏障检查后接收通知，最多十分钟，支持 Stop；不采集屏幕、录音、打开聊天、调用模型、接听或发消息。保留的旧通知不计入新来电测试。
- 网络 ADB 使用单独的 `adb_target`，例如 Tailscale IPv4 加无线调试连接端口。数据、权限和设备锁仍绑定原硬件序列号；每次身份检查额外读取 `ro.serialno`，再核对完整设备属性。原 USB 路径保持可用。

## 当前实测与限制

本机只读 WASAPI 清单发现一组完整的 VB-CABLE 输入／输出。它可沿用 M6 的语音录入路径，但这份清单没有证明微信通话下行与上行可独立使用，也没有启动采音或更改默认音频设备。

Windows 当前 Build 28120，满足微软进程音频回环接口的最低系统版本，是后续“只采集微信进程下行”的候选。该采集适配器尚未实现或实测；不能由系统版本或虚拟线存在推断双向音频可用。另一候选是两组独立虚拟线，但本机目前只检测到一组。

Find X6 在 Tailscale `oppo-find-x6` 上可达。初始 USB ADB 无设备、默认 TCP 5555 被拒绝；用户提供配对信息后配对成功，通过 mDNS 找到连接端口并建立 Tailscale ADB。硬件序列号匹配、八项属性只有固件指纹变化；已备份来源，创建 V2 私有配置并通过 Doctor，V1 文件哈希保持不变。**Companion 0.6 已构建、验证签名并安装，真实微信语音来电检测通过；双向音频仍未验收。** 不通过扫描端口或改动 V1 身份文件恢复连接。

21:21（北京时间），用户从「方便面」拨入并确认完成。窗口捕获一条真实微信通知回调，识别为语音来电；通知到本机记录约 0.498 秒，通知中的联系人标签符合测试对象。该标签核对仍不等于稳定账号／联系人身份绑定，所以证据继续保留 `caller_identity_verified:false`。会话正常结束、通知采集已关闭，模型请求／界面输入／接听／发送均为零，没有开始音频采集。记录为“真实来电通知识别通过”，不把 S5 的全部身份范围或 S6／S7 标为通过。详情见窗口内 `CALL_DETECTION.json`、`CALL_WINDOW_RESULT.json` 与 `DETECTION_REVIEW.json`。

## 使用入口

```powershell
cd D:\codex\Proj.DigitalLife\v2
.\start.ps1 -Command CallStatus
.\start.ps1 -Command CallAudioInventory -Python .\data\tts-env\Scripts\python.exe

# 需先连接/配对无线 ADB，并安装本轮 Companion。
# 设置连接端点，不修改硬件序列号；端口应来自手机当前无线调试页面。
$env:DIGITALLIFE_V2_ADB_TARGET = '100.64.0.10:实际连接端口'
.\start.ps1 -Command Doctor
.\start.ps1 -Command CallListen -CallApp wechat -Minutes 5 -Session data/sessions/NEW-M7-CALL
# 从另一终端停止：
.\start.ps1 -Command Stop -Session data/sessions/NEW-M7-CALL
```

网络端点也可写入 V2 私有设备配置的 `adb_target`。设备固件若更新，完整身份检查仍可能阻止会话；应核实同一设备再保存 V2 私有配置，不能关闭身份检查或改写 V1 文件。

`WINDOW_READY.json` 出现后才能开始拨入。`CALL_DETECTION.json` 只证明真实通知元数据，明确 `caller_identity_verified:false`、`calls_answered:0` 与 `two_way_conversation_verified:false`；不能当作指定联系人身份验收。尚需用真实微信版本确认分类／按钮样式，核对来电对象，再分别验证通话上下行、至少三轮、取消／超时／挂断与资源释放。

## 后续验收

1. 无线 ADB、Companion 0.6 与真实微信来电通知识别已通过；继续完成来电对象的稳定绑定。
2. 实现并验证微信进程下行采集，复用已验证虚拟麦克风作为上行候选；由对方说测试短句、确认听到 AI 短句，两端分别留证据。
3. 接入 LifeBrain 的接听选择与半双工轮次，实测三轮、AI 身份告知、对方挂断、静默超时、急停及音频释放。完成前继续报告实时通话不可用。

## 本轮验证

源码与独立安装 wheel 各 **417 项离线测试通过**，43 个运行模块逐字节一致；其中新增 22 项覆盖来电／普通消息区分、未知文案隔离、重复回调、视频类型、独立联系人配置、未验证音频禁止接听、接通与对话证据分离、结束不可重放、只读窗口清理、虚拟线歧义与网络设备身份。测试没有拨打／接听真实电话。

Wheel：`dist/digitallife_v2-2.0.0a27-py3-none-any.whl`，SHA-256：`9277e7c764d4bedc9dd05361d8014fcf7485975b009ab5e55aed4fb98e6d0af6`。Companion APK 的 SHA-256：`37274bd06bd2192557cc66207f661f278d8a9f878fc05706bf2a91e747902d89`。签名校验、安装版本 0.6 与本机 Doctor 均通过；这些结果不代替真实来电或双向音频验收。

私有记录位于忽略的 `data/m7-a27-source-tests.log`、`data/m7-a27-installed-tests.log`、`data/m7-a27-wheel-evidence.json`、`data/m7-audio-inventory-20261115.json`、`data/m7-network-profile-evidence.json`；拨入检测窗口为 `data/sessions/m7-wx-call-detection-20261115-01/`。

参考：[Android 通知分类](https://developer.android.com/reference/android/app/Notification#CATEGORY_CALL)、[Android 播放音频采集限制](https://developer.android.com/media/platform/av-capture)、[微软进程回环示例](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/)、[进程回环激活类型和最低版本](https://learn.microsoft.com/en-us/windows/win32/api/audioclientactivationparams/ne-audioclientactivationparams-audioclient_activation_type)。
