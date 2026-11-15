param(
    [ValidateSet('Doctor','Run','Status','Stop','VisionProbe','M3Probe','ReadingProbe','AudioProbe','SpeechProbe','NativeVoiceProbe','VoiceStatus','VoiceSynthesize','VoiceSend','VoiceReconcile','VoiceListen','ReplyFormatProbe','VirtualCableProbe','WechatTimedSelfProbe','WechatVoiceStatus','WechatVoiceListen','CallStatus','CallListen','CallAudioInventory','SocialReceive','M4Probe','M4Listen','M5Probe','M5Listen','GroupProbe','SocialInspect')][string]$Command = 'Run',
    [string]$Session = '',
    [ValidateRange(0.01,10)][double]$Minutes = 10,
    [string]$Profile = 'find-x6',
    [string]$Python = 'python',
    [switch]$Emergency,
    [switch]$EventsOnly,
    [switch]$ResumeProjection,
    [ValidateSet('qq','wechat','bilibili')][string]$SocialApp='qq',
    [ValidateSet('wechat','qq')][string]$CallApp='wechat',
    [ValidateSet('auto_reply','proactive_dm')][string]$SocialKind='auto_reply',
    [string]$ResumeOutbound='',
    [string]$SocialBinding='',
    [string[]]$InspectStep=@(),
    [switch]$InspectCurrent,
    [string]$GroupHint='',
    [string]$GroupReceipt='',
    [string]$RouteMarker='',
    [switch]$RequestedNow,
    [ValidateSet('watch','comment','share','link','review','reply','native')][string]$MediaKind='watch',
    [string]$SourceId='',
    [string]$ThreadId='',
    [ValidateSet('mic','voice_communication')][string]$MicrophoneSource='voice_communication',
    [string]$VoiceText='',
    [string]$VoiceRef='',
    [string]$VoiceTarget='self',
    [ValidateSet('dm','group')][string]$VoiceTargetKind='dm',
    [string]$VoiceIntent='',
    [double]$VoiceOpenedAfter=0,
    [switch]$ConfirmedVoiceRoute,
    [string]$VoiceOutbound='',
    [string]$VoiceMessageId='',
    [ValidateSet('text','voice')][string]$ReplyScenario='text',
    [string]$VoiceWav='',
    [string]$FFmpegExe='',
    [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
if ($Command -in @('Run','Status','Stop','VisionProbe','M3Probe','ReadingProbe','AudioProbe','SpeechProbe','NativeVoiceProbe','SocialReceive','M4Probe','M4Listen','M5Probe','M5Listen','GroupProbe','SocialInspect') -and -not $Session) { throw 'Session is required.' }
if ($Emergency -and $Command -ne 'Stop') { throw 'Emergency applies only to Stop.' }
if ($EventsOnly -and $Command -ne 'M3Probe') { throw 'EventsOnly applies only to M3Probe.' }
if ($ResumeProjection -and $Command -ne 'AudioProbe') { throw 'ResumeProjection applies only to AudioProbe after explicit observation review.' }
if ($ResumeOutbound -and ($Command -notin @('M4Probe','M5Probe') -or $ResumeOutbound -notmatch '^[a-f0-9]{32}$')) { throw 'ResumeOutbound requires M4Probe/M5Probe and an exact known-unsent outbound ID.' }
if ($SocialBinding -and ($Command -notin @('M4Probe','M4Listen','M5Probe','WechatVoiceListen') -or $SocialBinding -notmatch '^[a-f0-9]{64}$')) { throw 'SocialBinding requires a supported probe/listen command and an existing binding ID.' }
if ($ConfirmedVoiceRoute -and ($Command -ne 'WechatVoiceListen' -or -not $GroupHint -or $SocialBinding)) { throw 'ConfirmedVoiceRoute requires WechatVoiceListen and GroupHint without SocialBinding.' }
if ($Command -in @('VoiceSynthesize','VoiceSend','VoiceReconcile','VoiceListen','ReplyFormatProbe','VirtualCableProbe') -and -not $Session) { throw 'Voice conversion/send/reconcile/listen/probe requires a new Session.' }
if ($Command -eq 'VirtualCableProbe') {
    if (-not $VoiceWav -or -not $FFmpegExe) { throw 'VirtualCableProbe requires VoiceWav and FFmpegExe; select the local audio environment with Python.' }
    if (-not [IO.Path]::IsPathRooted($VoiceWav)) { $VoiceWav=Join-Path $PSScriptRoot $VoiceWav }
    if (-not [IO.Path]::IsPathRooted($FFmpegExe)) { $FFmpegExe=Join-Path $PSScriptRoot $FFmpegExe }
}
if ($Command -eq 'VoiceReconcile' -and ($VoiceOutbound -notmatch '^[a-f0-9]{32}$' -or $VoiceMessageId -notmatch '^-?\d+$')) { throw 'VoiceReconcile requires the original outbound ID and an actually observed native message ID.' }
if ($Command -eq 'VoiceSend' -and -not $VoiceIntent) { throw 'VoiceSend requires a stable VoiceIntent; unknown sends are never replayed.' }
if ($Command -in @('WechatVoiceStatus','WechatVoiceListen') -and -not $Session) { throw 'WeChat voice status/listen requires a new Session.' }
if ($Command -eq 'CallListen' -and -not $Session) { throw 'CallListen requires a new Session.' }
if ($Command -in @('CallStatus','CallAudioInventory') -and $Session) { throw 'Call status/inventory does not create a session.' }
if ($PrepareOnly -and $Command -ne 'WechatTimedSelfProbe') { throw 'PrepareOnly applies only to WechatTimedSelfProbe.' }
if ($Command -eq 'WechatTimedSelfProbe' -and (-not $Session -or -not $VoiceIntent -or -not $VoiceText)) { throw 'WechatTimedSelfProbe requires Session, VoiceIntent and VoiceText.' }
$v2Args = @('-u','-m','digitallife_v2',$Command.ToLowerInvariant())
if ($Command -in @('CallStatus','CallListen')) {
    $v2Args = @('-u','-m','digitallife_v2.call_cli',@{CallStatus='status';CallListen='listen'}[$Command],'--profile',$Profile)
    if ($Command -eq 'CallListen') { $v2Args += @('--app',$CallApp,'--minutes',$Minutes.ToString([Globalization.CultureInfo]::InvariantCulture)) }
}
if ($Command -eq 'CallAudioInventory') { $v2Args = @('-u','-m','digitallife_v2.audio_bridge') }
if ($Command -in @('VoiceStatus','VoiceSynthesize','VoiceSend','VoiceReconcile')) {
    $v2Args = @('-u','-m','digitallife_v2.voice_cli',@{VoiceStatus='status';VoiceSynthesize='synthesize';VoiceSend='send';VoiceReconcile='reconcile'}[$Command],'--profile',$Profile)
    if ($VoiceText) { $v2Args += @('--text',$VoiceText) }
    if ($VoiceRef) { $v2Args += @('--speech-ref',$VoiceRef) }
    if ($Command -eq 'VoiceSend') { $v2Args += @('--target',$VoiceTarget,'--target-kind',$VoiceTargetKind,'--intent',$VoiceIntent) }
    if ($Command -eq 'VoiceReconcile') { $v2Args += @('--outbound-id',$VoiceOutbound,'--message-id',$VoiceMessageId) }
}
if ($Command -eq 'VisionProbe') { $v2Args = @('-u','-m','acceptance.vision_probe') }
if ($Command -eq 'M3Probe') { $v2Args = @('-u','-m','acceptance.m3_content_events') }
if ($Command -eq 'ReadingProbe') { $v2Args = @('-u','-m','acceptance.reading_probe') }
if ($Command -eq 'SocialInspect') { $v2Args = @('-u','-m','acceptance.social_inspect') }
if ($Command -eq 'M4Probe') { $v2Args = @('-u','-m','acceptance.social_reply_probe') }
if ($Command -eq 'M4Listen') { $v2Args = @('-u','-m','acceptance.social_reply_listen') }
if ($Command -eq 'M5Probe') { $v2Args = @('-u','-m','acceptance.media_probe') }
if ($Command -eq 'M5Listen') { $v2Args = @('-u','-m','acceptance.media_reply_listen'); if (-not $RouteMarker) { throw 'M5Listen requires RouteMarker.' }; $v2Args += @('--marker',$RouteMarker) }
if ($Command -eq 'GroupProbe') { $v2Args = @('-u','-m','acceptance.group_probe') }
if ($Command -eq 'SocialReceive') { $v2Args = @('-u','-m','acceptance.social_receive') }
if ($Command -eq 'AudioProbe') { $v2Args = @('-u','-m','acceptance.audio_probe') }
if ($Command -eq 'SpeechProbe') { $v2Args = @('-u','-m','acceptance.speech_probe','--microphone-source',$MicrophoneSource) }
if ($Command -eq 'NativeVoiceProbe') { $v2Args = @('-u','-m','acceptance.native_voice_probe') }
if ($Command -eq 'VoiceListen') { $v2Args = @('-u','-m','acceptance.voice_reply_listen','--profile',$Profile,'--minutes',$Minutes.ToString([Globalization.CultureInfo]::InvariantCulture)) }
if ($Command -eq 'ReplyFormatProbe') { $v2Args = @('-u','-m','acceptance.reply_format_probe','--profile',$Profile,'--scenario',$ReplyScenario) }
if ($Command -eq 'WechatVoiceStatus') { $v2Args = @('-u','-m','acceptance.wechat_voice_status','--profile',$Profile) }
if ($Command -eq 'WechatVoiceListen') { $v2Args = @('-u','-m','acceptance.wechat_voice_listen','--profile',$Profile,'--minutes',$Minutes.ToString([Globalization.CultureInfo]::InvariantCulture)) }
if ($Command -eq 'VirtualCableProbe') { $v2Args = @('-u','-m','acceptance.virtual_cable_probe','--source',$VoiceWav,'--ffmpeg',$FFmpegExe) }
if ($Command -eq 'WechatTimedSelfProbe') {
    $v2Args = @('-u','-m','acceptance.windows_wechat_timed_probe','--profile',$Profile,'--intent',$VoiceIntent,'--text',$VoiceText)
    if ($PrepareOnly) { $v2Args += '--prepare-only' }
}
if ($Command -in @('VoiceListen','WechatVoiceListen') -and $VoiceOpenedAfter -gt 0) { $v2Args += @('--opened-after',$VoiceOpenedAfter.ToString([Globalization.CultureInfo]::InvariantCulture)) }
if ($EventsOnly) { $v2Args += '--events-only' }
if ($ResumeProjection) { $v2Args += '--resume-projection-prompt' }
if ($Command -eq 'M4Probe') { $v2Args += @('--app',$SocialApp,'--kind',$SocialKind) }
if ($Command -eq 'M4Listen') { $v2Args += @('--app',$SocialApp); if ($RouteMarker) { $v2Args += @('--marker',$RouteMarker) } }
if ($Command -eq 'M5Probe') { $v2Args += @('--kind',$MediaKind); if ($SourceId) { $v2Args += @('--source-id',$SourceId) } }
if ($Command -eq 'M5Probe' -and $ThreadId) { $v2Args += @('--thread-id',$ThreadId) }
if ($Command -eq 'GroupProbe') { $v2Args += @('--app',$SocialApp); if ($GroupHint) { $v2Args += @('--route-hint',$GroupHint) }; if ($GroupReceipt) { $v2Args += @('--receipt',$GroupReceipt) }; if ($RequestedNow) { $v2Args += '--requested-now' } }
if ($Command -eq 'WechatVoiceListen' -and $GroupHint) { $v2Args += @('--route-hint',$GroupHint) }
if ($ConfirmedVoiceRoute) { $v2Args += '--confirmed-existing-route' }
if ($Command -eq 'SocialInspect') { $v2Args += @('--app',$SocialApp); foreach ($v2Step in $InspectStep) { $v2Args += @('--step',$v2Step) }; if ($InspectCurrent) { $v2Args += '--current' } }
if ($Command -eq 'SocialInspect' -and $RouteMarker) { $v2Args += @('--read-marker',$RouteMarker) }
if ($ResumeOutbound) { $v2Args += @('--resume-outbound',$ResumeOutbound) }
if ($SocialBinding) { $v2Args += @('--binding-id',$SocialBinding) }
if ($Command -in @('Run','Doctor','VisionProbe','M3Probe','ReadingProbe','AudioProbe','SpeechProbe','NativeVoiceProbe','SocialReceive','M4Probe','M4Listen','M5Probe','M5Listen','GroupProbe','SocialInspect')) { $v2Args += @('--profile',$Profile) }
if ($Session) {
    if (-not [IO.Path]::IsPathRooted($Session)) { $Session = Join-Path $PSScriptRoot $Session }
    $v2Args += @('--session',$Session)
}
if ($Command -eq 'Run') { $v2Args += @('--minutes',$Minutes.ToString([Globalization.CultureInfo]::InvariantCulture)) }
if ($Emergency) { $v2Args += '--emergency' }
$v2OldPath = $env:PYTHONPATH
$v2OldKey = $env:PHONE_LIFE_API_KEY
$v2OldUtf8 = $env:PYTHONUTF8
$v2LoadedKey = $false
try {
    $env:PYTHONPATH = $PSScriptRoot
    $env:PYTHONUTF8 = '1'
    # Only an explicitly authorized Run may decrypt the existing credential. No secret file is modified.
    if ($Command -in @('Run','VisionProbe','M3Probe','ReadingProbe','AudioProbe','SocialReceive','M4Probe','M4Listen','M5Probe','M5Listen','GroupProbe','SocialInspect','VoiceListen','ReplyFormatProbe','WechatVoiceListen') -and -not $env:DIGITALLIFE_V2_API_KEY -and -not $env:PHONE_LIFE_API_KEY) {
        $v2SecretPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'data/deepseek.key.dpapi'
        if (Test-Path -LiteralPath $v2SecretPath) {
            $v2Secure = (Get-Content -LiteralPath $v2SecretPath -Raw).Trim() | ConvertTo-SecureString
            $env:PHONE_LIFE_API_KEY = [Net.NetworkCredential]::new('', $v2Secure).Password
            $v2LoadedKey = $true
        }
    }
    & $Python @v2Args
    $v2Exit = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $v2OldPath
    $env:PYTHONUTF8 = $v2OldUtf8
    if ($v2LoadedKey) { $env:PHONE_LIFE_API_KEY = $v2OldKey }
    $v2Secure = $null
}
exit $v2Exit
