"""User-facing copy catalog for the Gemini web TUI and its cookie authentication.

Every visible label, status line, chat notice and diagnostic is looked up here by a
stable message id, so presentation logic never embeds localized strings. The catalog
ships the zh-CN copy the TUI displays; placeholders use ``str.format`` field names.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

UI_TEXT: Final[Mapping[str, str]] = MappingProxyType({
    # Footer binding descriptions.
    "binding.send": "发送",
    "binding.sidebar": "侧栏",
    "binding.refresh": "刷新",
    "binding.revise": "重问",
    "binding.model": "换模型",
    "binding.quit": "退出",
    "binding.delete": "删会话",
    "binding.scroll_left": "左移",
    "binding.scroll_right": "右移",
    "binding.page_left": "翻屏←",
    "binding.page_right": "翻屏→",
    "binding.scroll_home": "行首",
    "binding.scroll_end": "行尾",
    # Layout.
    "app.title": "Gemini",
    "topbar.menu": "☰",
    "topbar.model": "模型 {name}",
    "topbar.model_unset": "(未选)",
    "topbar.quota_5h": "5h {remaining}",
    "topbar.quota_week": "周 {percent}%",
    "sidebar.title": " 会话",
    "sidebar.title_count": " 会话 · {count}",
    "sidebar.title_capped": " 会话 · 最近 100+",
    "button.sidebar": "侧栏",
    "button.revise": "重问",
    "button.model": "模型",
    "button.refresh": "刷新",
    "button.send": "发送",
    "row.untitled": "(无标题)",
    "row.pinned": "📌 ",
    "row.age": "[dim]{age} 前[/dim]",
    "row.no_age": "[dim]·[/dim]",
    "row.new_chat": "[b]＋ 新对话[/b]\n[dim]开一段全新对话[/dim]",
    "row.local_title": "Chat({cid}…)",
    "bubble.user": "你",
    "bubble.model": "Gemini",
    "bubble.sys": "·",
    "bubble.thoughts": "💡 思考",
    "bubble.placeholder": "…",
    "bubble.empty_reply": "(空回复)",
    "bubble.interrupted": "[回复中断] {kind}: {error}",
    "model.think_suffix": " · 深思",
    # Subtitles.
    "subtitle.connecting": "连接中…",
    "subtitle.connected": "已连接",
    "subtitle.offline": "未连接",
    "subtitle.new_chat": "新对话",
    # Status line.
    "status.connecting": "正在用本机浏览器 cookie 连接 Gemini…",
    "status.auth_failed": "未连接 —— 按上面的指引配置 cookie 后,Ctrl+R 重试。",
    "status.connect_failed": "连接失败,Ctrl+R 重试。",
    "status.ready": "就绪。",
    "status.ready_chat": "就绪 —— 接着这个会话聊,会同步到网页端。",
    "status.loading_history": "载入历史…",
    "status.no_chats": "账号里暂无历史会话(或列表尚未缓存)。点左栏首行「＋ 新对话」开新的。",
    "status.resetting": "从服务端重新拉取当前会话…",
    "status.reset_failed": "重置失败:{kind}: {error}",
    "status.reset_empty": "已重置:服务端此会话暂无内容。",
    "status.reset_done": "已从服务端重置为真实历史({count} 轮),重问/分叉的中间态已丢弃。",
    "status.input_empty": "输入框是空的,先打点字。",
    "status.busy": "Gemini 还在回复,稍候…",
    "status.offline_send": "尚未连接,无法发送。Ctrl+R 重试连接。",
    "status.streaming": "Gemini 正在回复…(发送已锁定)",
    "status.sidebar_shown": "侧栏已展开(Ctrl+K 收起)。",
    "status.sidebar_hidden": "侧栏已收起,对话区吃满整宽(Ctrl+K 或「侧栏」键叫回来)。",
    "status.busy_revise": "Gemini 还在回复,先等这轮结束再重问。",
    "status.nothing_to_revise": "这个会话还没有你发过的消息,无法重问。",
    "status.revised": "已回退到上一条,改完点「发送」即重新分叉。点乱了?按「刷新」(Ctrl+R)从服务端还原真实历史。",
    "status.reconnecting": "重连中…",
    "status.busy_refresh": "Gemini 还在回复,先等这轮结束再刷新。",
    "status.refresh_skipped": "列表无变化,已跳过重建。",
    "status.refreshed": "已刷新会话列表。",
    "status.nothing_to_delete": "现在没有打开任何已保存的会话,没什么可删。(新对话还没发出去 = 服务端还没有它。)",
    "status.delete_failed": "删除失败:{kind}: {error}",
    "status.delete_confirm": "⚠ 确认删除会话「{name}」?这会从你的 Google 账号永久删掉它(网页端同步消失,不可恢复)。"
                             "再按一次 Ctrl+D 确认;发消息 / 切会话 / 新建即取消。",
    "status.no_models": "你的账号没返回可选模型(list_models 为空),只能用账号默认那个。"
                        "网页版能选而这里没有 = 账号/地区没对这个逆向 API 开放。",
    "status.model_switched": "已切到 {label}{think}(已记住;当前会话下一条即生效;共 {count} 个组合)。",
    "status.model_save_failed": "模型选择没能保存:{error}",
    # Chat notices.
    "notice.connect_failed": "连接失败:{kind}: {error}",
    "notice.history_failed": "读取历史失败:{kind}: {error}",
    "notice.welcome": (
        "已连上你的 Gemini 网页账号。左栏是真实历史会话,选一条继续,"
        "或点左栏首行「＋ 新对话」开新的。这里发的消息会同步到网页端。\n"
        "· 顶栏右上「模型 XXX」= 现在用的模型(真名去掉 gemini- 前缀,切换时的提示里给全名)。"
        "按「模型」(Ctrl+G)在账号能用的模型间切换;"
        "选好会**记住**,切会话、重启都不变,只有你再按才换。\n"
        "· 「重问」(Ctrl+E):把你上一条填回输入框、砍掉那一轮,改完重发(同一会话内分叉,不新开)。\n"
        "· 「刷新」(Ctrl+R):从服务端把当前会话拉回真实状态 —— 重问点乱了/分叉多了,按它一键回退到"
        "账号里此刻真正保存的样子(顺带刷新左栏列表)。\n"
        "· 新会话 = 点左栏首行「＋ 新对话」;删会话 = Ctrl+D 按两下确认(把**当前会话**从你 Google "
        "账号永久删掉,网页端也消失 —— 不是清屏,是真删,所以不做成按钮免得误触)。\n"
        "· 退出 = Ctrl+Q(手机上先点键盘条的 Ctrl 再按 Q)。它同样**不在底栏**:"
        "底栏最左那格滚表时是「← 左移」,退出摆在那儿等于一滑手就没。"
    ),
    "notice.no_model_list": "模型:账号没返回可选清单(list_models 为空),只能用账号默认的那个。",
    "notice.model_list": "你账号能用的模型(「模型」按钮 / Ctrl+G 在这些之间循环):",
    "notice.model_current": "  ▸ {label}",
    "notice.model_other": "  · {label}",
    "notice.model_dropped": "上次记住的模型已不可选(id={model_id}…),已改选账号里第一个可用模型。",
    "notice.new_chat": "新对话。直接输入开始,发送后会出现在左栏与网页端。",
    "notice.deleted": "已把会话「{name}」从你的 Google 账号删除(网页端也没了)。",
    # Upstream private API drift.
    "upstream.title": "上游库不兼容",
    "upstream.missing": "gemini_webapi 里找不到 {name}(库可能升级改了内部):{effect}。",
    "upstream.effect_recent": "会话列表只能用库自己缓存的那份,不会主动重拉",
    "upstream.effect_registry": "选中的模型解析不出来,发消息改用账号默认模型",
    "upstream.effect_metadata": "会话锚点没有拆成独立副本",
    "upstream.effect_default": "模块级默认锚点没有复位",
    # Authentication.
    "auth.source_env": "环境变量 cookie",
    "auth.source_browser": "浏览器自动提取",
    "auth.source_file": "本地文件 cookie",
    "auth.duplicate": "{label}: 与「{previous}」那份完全相同,跳过",
    "auth.rejected": "{label}: 认证被拒({error})",
    "auth.exception": "{label}: {kind}: {error}",
    "auth.unauthenticated": "{label}: 会话未被服务端认可(account_status={name} {description})",
    "auth.browser_empty": "浏览器自动提取: 未取到 cookie(可能 headless 下 Keychain 无法授权,或浏览器未登录)",
    "auth.diagnostics": "\n诊断:\n  ",
    "auth.cookies_unreadable": "登录成功,但读不出 client.cookies({kind}),没写 {path}。",
    "auth.cookie_write_failed": "登录成功,但 cookie 没能写进 {path}:{kind}: {error}。下次纯 SSH 启动读不到这份缓存。",
    "auth.guidance": (
        "无法连上你的 Gemini 网页账号。\n\n"
        "若下面诊断里写着「会话未被服务端认可 / UNAUTHENTICATED」,意思是 cookie **过期了**\n"
        "(不是没配):Google 那边这个登录会话已失效。最快的修法 —— 在 Mac 的浏览器里打开\n"
        "https://gemini.google.com 确认还是登录态(掉了就重新登一次),然后重开本工具即可:\n"
        "会自动抽浏览器里的新 cookie 并覆盖掉本地缓存 {cookie_file}。\n\n"
        "首选(自动):本工具跑在 Mac 本机,会直接读本机浏览器里 gemini.google.com 的登录 cookie。\n"
        "  · 请确认本机某个浏览器(Chrome/Brave/Edge/Firefox/Safari)已登录 gemini.google.com。\n"
        "  · 若是 Chrome 且你从纯 SSH 启动:macOS 首次会弹「允许访问钥匙串」框 —— 需在 Mac 上\n"
        "    物理点一次「始终允许」,之后 SSH 启动即可静默通过。\n\n"
        "兜底(手动贴 cookie):在已登录的浏览器里按 F12 → Application/存储 → Cookies →\n"
        "https://gemini.google.com,复制 __Secure-1PSID 与 __Secure-1PSIDTS 两个值,任选其一:\n"
        "  A) 写进文件 {cookie_file}(每行一个,chmod 600):\n"
        "        __Secure-1PSID=粘贴第一个值\n"
        "        __Secure-1PSIDTS=粘贴第二个值\n"
        "  B) 或导出环境变量后再启动:\n"
        "        export GEMINI_1PSID=...\n"
        "        export GEMINI_1PSIDTS=...\n"
    ),
})


def text(message_id: str, **fields: object) -> str:
    """Return the catalog copy for ``message_id`` with ``str.format`` placeholders filled."""
    template = UI_TEXT[message_id]
    return template.format(**fields) if fields else template
