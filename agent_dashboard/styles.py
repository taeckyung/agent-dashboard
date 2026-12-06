"""The stylesheet of the web workplace. One accent colour: it marks what needs the user's answer and what is selected."""

THEMES = [("light", "라이트"), ("dark", "다크"), ("green", "그린"), ("purple", "퍼플"),  # the first is the stylesheet's own colours
          ("darkmodern", "Dark Modern"), ("lightmodern", "Light Modern"), ("monokai", "Monokai"),
          ("solarizeddark", "Solarized Dark"), ("solarizedlight", "Solarized Light"), ("quietlight", "Quiet Light")]  # then VS Code's built-in themes

CSS = """
:root { --accent:#00449E; --accent-bg:#EDF2FA; --ink:#1D1C1D; --mid:#454447; --soft:#7C7B80; --line:#E3E3E6;
  --hover:#EBEBED; --side:#1A1D21; --side-ink:#C9CACC; --side-hover:#2A2E34; --danger:#B42318; --bg:#F5F5F6; --field:#C6C8CE;
  --font:"Pretendard","Noto Sans KR",-apple-system,"Apple SD Gothic Neo","NanumGothic","Malgun Gothic",sans-serif;
  --mono:"JetBrains Mono","D2Coding",ui-monospace,Menlo,Consolas,monospace; }
/* colour themes, chosen in the sidebar's settings: the same variables, other values */
:root[data-theme="dark"] { color-scheme:dark; --accent:#3B82F6; --accent-bg:#1C2A40; --ink:#E6E6E8; --mid:#B9BAC0; --soft:#8E9097; --line:#34373D;
  --hover:#24272C; --side:#101215; --side-hover:#262A30; --danger:#F97066; --bg:#17191D; --field:#4A4E56; }
:root[data-theme="green"] { --accent:#1E6B45; --accent-bg:#EAF4EE; --side:#16231C; --side-hover:#24372D; }
:root[data-theme="purple"] { --accent:#5B3FA8; --accent-bg:#F1EDFA; --side:#1D1A2A; --side-hover:#2D2840; }
/* VS Code's built-in themes: their editor, foreground and button colours; the sidebar stays dark since its text is white */
:root[data-theme="darkmodern"] { color-scheme:dark; --accent:#298EDB; --accent-bg:#20303B; --ink:#CCCCCC; --mid:#B5B5B5; --soft:#9D9D9D; --line:#2B2B2B;
  --hover:#2A2D2E; --side:#181818; --side-hover:#2A2D2E; --danger:#F85149; --bg:#1F1F1F; --field:#3C3C3C; }
:root[data-theme="lightmodern"] { --accent:#005FB8; --accent-bg:#E6EFF8; --ink:#3B3B3B; --mid:#616161; --soft:#767676; --line:#E5E5E5;
  --hover:#F2F2F2; --side:#181818; --side-hover:#2A2D2E; --bg:#fff; --field:#CECECE; }
:root[data-theme="monokai"] { color-scheme:dark; --accent:#FA4989; --accent-bg:#472D31; --ink:#F8F8F2; --mid:#CCCCC7; --soft:#90908A; --line:#414339;
  --hover:#3E3D32; --side:#1E1F1C; --side-hover:#3E3D32; --danger:#FD971F; --bg:#272822; --field:#414339; }
:root[data-theme="solarizeddark"] { color-scheme:dark; --accent:#3794D6; --accent-bg:#083B4E; --ink:#EEE8D5; --mid:#C0C4BB; --soft:#839496; --line:#073642;
  --hover:#004454; --side:#00212B; --side-hover:#004454; --danger:#F97066; --bg:#002B36; --field:#586E75; }
:root[data-theme="solarizedlight"] { --accent:#1E6FA8; --accent-bg:#E7E8DD; --ink:#073642; --mid:#30525C; --soft:#5F747B; --line:#EEE8D5;
  --hover:#EEE8D5; --side:#002B36; --side-hover:#073642; --bg:#FDF6E3; --field:#93A1A1; }
:root[data-theme="quietlight"] { --accent:#705697; --accent-bg:#E8E5EC; --ink:#333333; --mid:#616161; --soft:#6E6E6E; --line:#E0E0E0;
  --hover:#EBEBEB; --side:#2B2533; --side-hover:#3D3548; --bg:#F5F5F5; --field:#C4C4C4; }
:root[data-theme="dark"] .flow svg,
:root[data-theme="darkmodern"] .flow svg,
:root[data-theme="monokai"] .flow svg,
:root[data-theme="solarizeddark"] .flow svg { background:#fff; border-radius:8px; }
:root[data-theme="dark"] .av:not(.me),
:root[data-theme="darkmodern"] .av:not(.me),
:root[data-theme="monokai"] .av:not(.me),
:root[data-theme="solarizeddark"] .av:not(.me) { background:#3A3D44; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.47 var(--font); -webkit-font-smoothing:antialiased; }
a { color:inherit; text-decoration:none; }
h1, h2 { margin:0; }
button { font:inherit; cursor:pointer; }
.app { height:100vh; height:100dvh; display:grid; grid-template-columns:264px minmax(0,1fr); overflow:hidden; }
.app.panel { grid-template-columns:264px minmax(0,1fr) var(--pane, 420px); }
.app { padding-left:env(safe-area-inset-left); padding-right:env(safe-area-inset-right); }  /* a phone on its side: clear of the notch (0 elsewhere) */

/* sidebar */
.side { background:var(--side); color:var(--side-ink); padding:14px 8px; display:flex; flex-direction:column; gap:1px; min-height:0; overflow:hidden; }
.side .sidescroll { flex:1; min-height:0; overflow-y:auto; display:flex; flex-direction:column; gap:1px; margin:0 -8px; padding:0 8px; }  /* only the list scrolls: the usage and settings under it do not, nor does the scrollbar reach them */
.side .sidescroll::-webkit-scrollbar { width:6px; }
.side .sidescroll::-webkit-scrollbar-track { background:transparent; }
.side .sidescroll::-webkit-scrollbar-thumb { background:rgba(255,255,255,.16); border-radius:99px; }
.side .sidescroll::-webkit-scrollbar-thumb:hover { background:rgba(255,255,255,.32); }
.side .sidescroll::-webkit-scrollbar-button { display:none; }
@supports (-moz-appearance:none) { .side .sidescroll { scrollbar-width:thin; scrollbar-color:rgba(255,255,255,.2) transparent; } }  /* Firefox has no pseudo-elements for it; Chrome and Safari take the ones above (they would be ignored beside scrollbar-color) */
.side .ws { display:flex; justify-content:space-between; align-items:center; padding:2px 10px 12px; color:#fff; font-weight:800; font-size:17px; }
.side .new { font-size:13px; font-weight:700; color:var(--side); background:#fff; border-radius:6px; padding:4px 10px; }
.side .search { margin:0 4px 10px; }
.side .search input { width:100%; padding:6px 10px; border-radius:6px; border:0; background:var(--side-hover); color:#fff; font:inherit; font-size:13px; }
.side .search input::placeholder { color:#8D9096; }
.side .it { display:flex; align-items:center; gap:8px; padding:4px 10px; border-radius:6px; white-space:nowrap; overflow:hidden; flex:none; }
.side .it:hover { background:var(--side-hover); }
.side .it .nm { overflow:hidden; text-overflow:ellipsis; flex:1; }
.side .it .hash { color:#7E8188; display:inline-block; width:14px; margin-right:8px; text-align:center; }
.side .it.unread { color:#fff; font-weight:700; }
.side .it.fresh { color:#fff; font-weight:600; }  /* a reply not yet seen: bold like Slack, no number */
.side .it.on { background:rgba(255,255,255,.12); color:#fff; }  /* where the user is: a soft mark, so what waits stays the brightest */
.side .tg, .side .subs { display:flex; flex-direction:column; gap:1px; flex:none; }
.side .tg.shut .subs { display:none; }
.side .rest { display:flex; flex-direction:column; gap:1px; }
.side .tg:not(.all) .rest, .side .tg.all .showall .less, .side .tg:not(.all) .showall .fewer { display:none; }
.side .fold { flex:none; align-self:stretch; width:18px; margin:0 -8px 0 -6px; padding:0; border:0; background:none; color:#7E8188; font:inherit; font-size:11px; cursor:pointer; }
.side .fold::before { content:"▾"; }
.side .tg.shut .fold::before { content:"▸"; }
.side .it.on .hash, .side .it.on .more { color:#fff; }
.side .badge { font-size:12px; font-weight:700; background:#fff; color:var(--side); border-radius:99px; padding:0 7px; line-height:18px; }
.side .topic { cursor:grab; }
.side .topic.dragging { opacity:.4; }
.side .topic.over-top { box-shadow:0 -2px 0 #fff; }
.side .topic.over-bottom { box-shadow:0 2px 0 #fff; }
.side .topic.into { background:var(--accent); color:#fff; }
.side .star { color:#E8B339; font-size:12px; }
.side .sidedock { flex:none; margin:0 -8px -14px; padding:0 8px; background:var(--side); }  /* usage and settings stay at the bottom left, under the list */
.side .foot { color:#8D9096; font-size:13px; }
.side .foot2 { color:#8D9096; font-size:13px; }
.side .usage { margin:6px -8px 0; padding:8px 18px 10px; background:var(--side); color:#8D9096; font-size:12px; line-height:1.4; white-space:pre-line; border-top:1px solid var(--side-hover); }
.side .usage.bars { display:flex; flex-direction:column; gap:7px; white-space:normal; }
.side .ub { display:grid; grid-template-columns:1fr auto; gap:3px 8px; align-items:baseline; --bar:color-mix(in srgb,var(--accent),#fff 40%); }  /* the sidebar is dark in every theme: a lightened accent stays visible on it */
.side .ub .un { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--side-ink); }
.side .ub b { font-weight:600; font-variant-numeric:tabular-nums; color:var(--side-ink); }
.side .ub i { grid-column:1/-1; height:4px; border-radius:2px; background:var(--side-hover); background-image:linear-gradient(var(--bar),var(--bar)); background-repeat:no-repeat; background-size:var(--used) 100%; }
.side .ub small { grid-column:1/-1; font-size:11px; color:#8D9096; }
.side .ub.warn { --bar:#F59E0B; }
.side .ub.hot { --bar:#EF4444; }
.side button.it { background:none; border:0; font:inherit; font-size:13px; color:#8D9096; cursor:pointer; text-align:left; }
.side button.it[hidden] { display:none; }
.side .sub[draggable] { cursor:grab; }
.side .more { color:#8D9096; letter-spacing:1px; padding:0 2px; }
.side .sec { font-size:13px; color:#8D9096; padding:14px 10px 4px; }
.side .sub { padding-left:32px; font-size:14px; }
.side .sub.done { color:#8D9096; }
.side .sub.bulk { color:#7E8188; font-size:13px; }  /* 'show all' and 'archived': actions on the list, not sessions in it: quiet, one size (the button and the link would differ) */
.side .sub .dotq { width:8px; height:8px; border-radius:50%; background:color-mix(in srgb,var(--accent),#fff 40%); flex:none; }  /* waits for the user: the accent, lightened for the dark sidebar */
.side .sub .ring { width:9px; height:9px; box-sizing:border-box; border-radius:50%; border:2px solid #8D9096; border-top-color:transparent; animation:spin 1.6s linear infinite; flex:none; }  /* running */
@keyframes spin { to { transform:rotate(360deg); } }
.side .add summary { font-size:13px; color:#8D9096; padding:8px 10px; cursor:pointer; list-style:none; }
.side .add summary::-webkit-details-marker { display:none; }
.side .add form { padding:0 10px 8px; display:grid; gap:6px; }
.side .settings { flex:none; margin:2px 0 14px; }  /* the last line of the dock, under the usage bars */
.side .ws .new { border:0; cursor:pointer; font-family:inherit; }

/* main column */
.main { display:flex; flex-direction:column; min-width:0; min-height:0; position:relative; }
.app > .main:only-child { grid-column:1 / -1; }  /* a page without the sidebar (first setup, login): the whole window, not the sidebar's column */
.head { padding:12px 20px 0; border-bottom:1px solid var(--line); }
.head .menu-btn { display:none; }
.head .crumb { font-size:13px; color:var(--soft); min-height:4px; }
.head .row1 { display:flex; align-items:center; gap:10px; }
.head h1 { font-size:18px; font-weight:800; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.head .count { color:var(--accent); font-size:18px; font-weight:800; }
.head .close { margin-left:auto; padding:0 6px; font-size:22px; line-height:1; color:var(--soft); }
.head .close:hover { color:var(--ink); }
.tabs .right .set { border-left:1px solid var(--line); padding-left:10px; }
.skillform label > input:only-child { margin-left:0; }  /* a field under its heading, with no words before it */
.skillform .line.savebar { position:sticky; bottom:0; margin:16px 0 0; padding:10px 0; background:var(--bg); border-top:1px solid var(--line); }
.sets { max-width:640px; }  /* the general settings: boxed groups, each field under its name */
.sets .card { border:1px solid var(--line); border-radius:10px; padding:16px 18px; margin:0 0 14px; }
.sets .card h2 { margin:18px 0 6px; }
.sets .card h2:first-child { margin-top:0; }
.sets .card label:not(.line) { display:block; margin:10px 0 0; }
.sets .card label > input:not([type=checkbox]) { display:block; width:100%; margin:6px 0 0; }
.sets .card label > select { display:block; margin:6px 0 0; }
.sets .card input[type=password] { font:inherit; font-size:14px; padding:6px 10px; border:1px solid var(--field); border-radius:7px; background:var(--bg); color:var(--ink); }
.sets .card select { width:auto; min-width:180px; }
.sets .card .line { margin:12px 0 0; }
.sets .line.savebar { margin:0; padding:12px 0; border-top:0; }
.sets .role .t { display:flex; align-items:baseline; gap:10px; }
.sets .role .lead { font-size:12px; color:var(--accent); }
.sets .role .acts { margin-left:auto; display:flex; gap:14px; align-items:baseline; }
.sets .role .acts a { color:var(--accent); font-size:13px; }
.sets .role .acts .btn { padding:0; font-size:13px; color:var(--soft); }
.sets .role .s { margin-top:6px; font-size:13.5px; color:var(--mid); }
.sets .role .m { margin-top:4px; font-size:12.5px; color:var(--soft); overflow-wrap:anywhere; }
.sets .card fieldset { border:0; padding:0; margin:0; }
.sets .card legend { padding:0; font-size:13px; color:var(--mid); }
.sets .card textarea { max-width:none; }
.pad.sets { max-width:680px; padding-bottom:0; box-sizing:border-box; }
.tabs { display:flex; gap:20px; margin-top:8px; min-height:12px; }
.tab { padding:4px 0 8px; font-size:14px; color:var(--soft); border-bottom:2px solid transparent; white-space:nowrap; }
.tab.on { color:var(--ink); font-weight:700; border-color:var(--ink); }
.tabs .right { margin-left:auto; display:flex; align-items:center; gap:10px; padding-bottom:8px; font-size:13px; color:var(--soft); }
.stack { display:flex; }
.stack .av, .tabs .right > .av { width:22px; height:22px; font-size:11px; border-radius:5px; margin-left:-4px; box-shadow:0 0 0 2px var(--bg); }
.pill { font-size:12px; padding:2px 10px; border-radius:99px; background:var(--hover); color:var(--mid); white-space:nowrap; }
.pill.need { background:var(--accent); color:#fff; font-weight:700; }
.scroll { flex:1; min-height:0; overflow-y:auto; }
.pad { padding:16px 20px; }
.hint { color:var(--soft); font-size:13px; margin:6px 0; }
.link { color:var(--accent); text-decoration:underline; }
.ok { color:#1a7f37; font-weight:700; }
table.plain { border-collapse:collapse; margin:10px 0; font-size:14px; }
table.plain th, table.plain td { border:1px solid var(--line); padding:5px 12px; text-align:left; }
table.plain th { background:var(--hover); }
#toast { position:fixed; left:50%; bottom:28px; transform:translateX(-50%); background:var(--ink); color:var(--bg); padding:10px 16px; border-radius:8px; font-size:14px; max-width:min(560px,90vw); z-index:20; box-shadow:0 6px 20px rgba(0,0,0,.25); }
.hint.pad { padding:16px 20px; margin:0; }
.hint.readonly { margin:6px 20px 18px; }
.warn { color:var(--danger); font-size:13px; margin:6px 0; }
.scroll h2 { font-size:14px; margin:22px 0 8px; }
.scroll h2:first-child { margin-top:0; }
.line { display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:8px 0; }
input:not([type]), input[type=text], select { font:inherit; font-size:14px; padding:6px 10px; border:1px solid var(--field); border-radius:7px; background:var(--bg); color:var(--ink); max-width:100%; }
label { font-size:13px; color:var(--mid); }

/* buttons */
.btn { display:inline-block; font:inherit; font-size:13px; padding:4px 12px; border-radius:7px; border:1px solid var(--field); background:var(--bg); color:var(--ink); white-space:nowrap; cursor:pointer; }
.btn.pri { background:var(--accent); border-color:var(--accent); color:#fff; font-weight:700; }
.btn.txt { border-color:transparent; background:none; color:var(--mid); padding:4px 6px; }
.btn.txt:hover { background:var(--hover); }
.btn.danger { color:var(--danger); border-color:var(--danger); }
.btn[disabled], .send[disabled] { opacity:.5; cursor:default; }

/* session rows in the main column */
.row { display:block; padding:10px 20px; border-bottom:1px solid var(--line); }
.row:hover { background:var(--hover); }
.row .t { display:flex; justify-content:space-between; gap:10px; }
.row .t > span:first-child { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.row .t > span:last-child { font-size:12px; color:var(--soft); white-space:nowrap; }
.at { flex:none; margin-left:6px; font-size:12px; font-weight:400; color:var(--soft); }
.row.need .t > span:first-child { font-weight:800; }
.row .s { color:var(--soft); font-size:13.5px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.row .st { font-size:12px; color:var(--soft); }
.row mark { background:color-mix(in srgb,var(--accent) 22%,transparent); color:inherit; border-radius:3px; }  /* the words searched for */
.row.need .st { color:var(--accent); font-weight:700; }
.search.big { padding:12px 20px; border-bottom:1px solid var(--line); }
.search.big input { width:100%; }

/* messages */
.msgs { flex:1; min-height:0; overflow-y:auto; padding:8px 0 6px; }
.day { display:flex; align-items:center; gap:12px; padding:6px 20px; font-size:13px; font-weight:700; }
.day::before, .day::after { content:""; flex:1; height:1px; background:var(--line); }
.day span { border:1px solid var(--line); border-radius:99px; padding:2px 12px; }
.msg { display:grid; grid-template-columns:36px minmax(0,1fr); gap:10px; padding:7px 20px; }
.msg:hover { background:var(--hover); }
.msg.sel { background:var(--accent-bg); }
.av { width:36px; height:36px; border-radius:7px; background:#DDDEE1; color:var(--mid); font-weight:800; font-size:15px; display:flex; align-items:center; justify-content:center; flex:none; }
.av.me { background:var(--ink); color:var(--bg); }
.msg .l1 { display:flex; align-items:baseline; gap:8px; }
.msg .nm { font-weight:800; }
.msg .tm, .pane .tm { font-size:12px; color:var(--soft); }
.msg .to { font-size:13px; color:var(--mid); border:1px solid var(--line); border-radius:99px; padding:0 9px; line-height:20px; white-space:nowrap; }
.msg .body { overflow-wrap:anywhere; }
.msg.rec .body { color:var(--soft); }
.msg .sum { white-space:pre-wrap; }
.qmark { font-size:13px; font-weight:700; color:var(--accent); white-space:nowrap; }
.closed { color:var(--soft); font-size:13.5px; display:flex; gap:10px; align-items:center; margin-top:2px; }
.closed s { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.step > summary { font:12.5px/1.7 var(--mono); color:var(--soft); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; cursor:pointer; list-style:none; }
.step > summary::-webkit-details-marker { display:none; }
.step > summary::before { content:"▸ "; }
.step[open] > summary::before { content:"▾ "; }
.step b { color:var(--mid); font-weight:600; }
.todo { list-style:none; margin:4px 0; padding:0; font-size:13px; line-height:1.7; }
.todo .completed { color:var(--soft); text-decoration:line-through; }
.todo .in_progress { font-weight:600; }
.out { font:12px/1.6 var(--mono); color:var(--soft); border-left:2px solid var(--line); margin:2px 0 6px 5px; padding-left:12px; white-space:pre-wrap; overflow-wrap:anywhere; max-height:260px; overflow-y:auto; }
.box { border:1px solid var(--line); border-radius:10px; padding:12px 14px; margin:8px 20px 8px 66px; }
.box.need { border-color:var(--accent); background:var(--accent-bg); }
.box .ttl { color:var(--accent); display:block; }
.box .code { font:12.5px/1.6 var(--mono); background:var(--bg); border:1px solid var(--line); border-radius:7px; padding:7px 10px; margin:6px 0 10px; color:var(--mid); white-space:pre-wrap; overflow-wrap:anywhere; max-height:260px; overflow:auto; }
.box .acts { display:flex; gap:6px; flex-wrap:wrap; }
.box label { display:block; margin:4px 0; }

/* what waits, and the input box under it */
.working { font-size:13.5px; color:var(--mid); margin:0 20px; padding:4px 0 8px; }
.working .who { min-width:0; }
.working .agents { display:flex; gap:10px; overflow-x:auto; overscroll-behavior-x:contain; align-items:flex-start; padding-bottom:2px; }  /* one card per agent, side by side: the row scrolls sideways when they do not fit */
.working .agent { flex:1 0 280px; min-width:0; box-sizing:border-box; border:1px solid var(--line); border-radius:10px; padding:9px 12px; background:var(--bg); height:150px; overflow-y:auto; overscroll-behavior:contain; }
.working .agent .who { display:flex; align-items:center; flex-wrap:wrap; column-gap:5px; }
.working .agent .who .el { margin-left:auto; font-variant-numeric:tabular-nums; color:var(--soft); }
.working .agent .st { flex:1 1 100%; color:var(--soft); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.working .agent .st { min-height:1.5em; }  /* kept even when empty: every card is as high as the next */
.working .agent .body { margin-top:2px; overflow-wrap:anywhere; line-height:1.5; height:4.5em; overflow:hidden; }  /* room for exactly 3 lines, filled or not */
.working .agent .sum, .working .agent .tail > div { white-space:pre; overflow:hidden; text-overflow:ellipsis; }  /* each line one line, cut with an ellipsis */
.working .agent .tail { display:block; }
.working .sum { white-space:pre-wrap; }  /* a summary is lines of "- ": kept as lines, as in the talk */
.working .tail { display:flex; flex-direction:column-reverse; line-height:1.5; max-height:4.5em; overflow:hidden; }  /* the end of the text: at most 3 screen lines, whatever wraps */
.working .wait { color:var(--soft); }
/* with nothing between them (no question, no queued message) the cards stand on the input box, as wide as it */
#working:has(+ #dock:empty) > .working:not(:has(> .who)) { padding-bottom:0; }
#working:has(+ #dock:empty) > .working:not(:has(> .who)) .agents { padding-bottom:0; }
#working:has(+ #dock:empty) > .working:not(:has(> .who)) .agent { border-radius:12px 12px 0 0; border-bottom:0; }
#working:has(.agents):not(:has(.working > .who)) + #dock:empty ~ .composer { border-top-left-radius:0; border-top-right-radius:0; }
.msg .tm .el, .msg .tm .el:not(:empty)::before { font-variant-numeric:tabular-nums; }
.msg .tm .el:not(:empty)::before { content:" · "; }
.pulse { display:inline-block; width:8px; height:8px; border-radius:50%; background:var(--accent); margin-right:8px; animation:pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 50% { opacity:.25; } }
.dock { margin:0 20px; border:1px solid var(--accent); border-radius:12px 12px 0 0; border-bottom:0; background:var(--accent-bg); max-height:40vh; overflow-y:auto; }
.dock .dh { font-size:12.5px; font-weight:700; color:var(--accent); padding:7px 14px 2px; }
.q { display:flex; flex-wrap:wrap; align-items:center; gap:6px; padding:5px 8px 5px 14px; }
.q + .q { border-top:1px solid #D5E0F2; }
.q .who { font-size:12.5px; color:var(--soft); width:52px; flex:none; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.q .t { font-weight:700; margin-right:auto; overflow-wrap:anywhere; flex:1 1 14em; min-width:min(14em,100%); }  /* never squeezed to a column of single letters by long choices: they wrap below instead */
.q .acts { flex-wrap:wrap; }
.q .opt { white-space:normal; text-align:left; }
.q .acts { display:flex; gap:6px; }
.q.stalled .t { font-weight:400; color:var(--mid); }  /* a session that stopped: told, not asked */
.inbox .q.stalled .k { color:var(--soft); }
.opt { position:relative; cursor:pointer; }
.opt input { position:absolute; opacity:0; width:0; height:0; }
.opt:has(input:checked) { background:var(--accent); border-color:var(--accent); color:#fff; font-weight:700; }
.opt:has(input:focus-visible) { outline:2px solid var(--accent); outline-offset:2px; }
.send-picks { justify-content:flex-end; }
.pick:disabled { background:var(--line); border-color:var(--line); color:var(--soft); opacity:1; }
.q .x, .pane .x { border:0; background:none; color:var(--soft); padding:0 6px; font-size:18px; line-height:1; cursor:pointer; }
.q .x:hover, .pane .x:hover { color:var(--ink); }
.composer { margin:0 20px 18px; border:1px solid var(--field); border-radius:12px; padding:10px 12px 8px; background:var(--bg); }
#dock:not(:empty) ~ .composer { border-radius:0 0 12px 12px; }
.composer textarea { width:100%; border:0; padding:0; resize:none; min-height:30px; max-height:40vh; outline:none; font:inherit; color:var(--ink); background:none; display:block; }
.composer .bar { display:flex; align-items:center; gap:4px; }
.composer .bar .sp { margin-left:auto; }
.composer .atts { display:flex; gap:8px; flex-wrap:wrap; }
.composer .atts:not(:empty) { margin-bottom:8px; }
.attach input { display:none; }
.composer .mic { display:inline-flex; align-items:center; align-self:stretch; }
.composer .mic[hidden] { display:none; }
.composer .mic.on { background:var(--danger); color:#fff; }
.micnote { font-size:12px; color:var(--danger); }
.composer { position:relative; }
.menu { position:absolute; left:8px; right:8px; bottom:calc(100% + 6px); max-height:300px; overflow-y:auto; background:var(--bg); border:1px solid var(--line); border-radius:10px; box-shadow:0 6px 20px rgba(0,0,0,.12); padding:5px; z-index:6; }
.menu div { display:flex; gap:10px; align-items:baseline; padding:5px 10px; border-radius:6px; cursor:pointer; }
.menu div.on { background:var(--accent-bg); }
.menu b { font-weight:700; white-space:nowrap; }
.menu span { color:var(--soft); font-size:13px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; flex:1; }
.menu i { font-style:normal; font-size:12px; color:var(--soft); white-space:nowrap; }
.starform { display:inline; }
.starbtn { border:0; background:none; font-size:18px; line-height:1; color:var(--soft); padding:0 2px; }
.starbtn.on { color:#E8B339; }
.row.skill form { margin-top:4px; }
.row.skill .t a { color:var(--accent); font-size:13px; }
.skillform label { display:block; margin:10px 0; }
.skillform textarea { display:block; width:100%; max-width:760px; font:13px/1.6 var(--mono); padding:8px 10px; border:1px solid var(--field); border-radius:7px; margin-top:4px; background:var(--bg); color:var(--ink); }
.skillform input { margin-left:6px; }
.composer .cut, .composer .stop { display:none; }
#working:has(.pulse) ~ .composer .cut,
#thread:has(.msg.live) ~ .composer .cut { display:inline-block; margin-right:6px; }
#working:has(.who) ~ .composer:has(textarea:placeholder-shown) .send,
#thread:has(.msg.live) ~ .composer:has(textarea:placeholder-shown) .send { display:none; }
#working:has(.who) ~ .composer:has(textarea:placeholder-shown) .stop,
#thread:has(.msg.live) ~ .composer:has(textarea:placeholder-shown) .stop { display:inline-block; }
.send, .stop { width:32px; height:28px; border:0; border-radius:7px; background:var(--accent); color:#fff; font-weight:800; }
.stop { background:#C0392B; }
.composer .send .cutin { display:none; }  /* while agents work the arrow says what it does: it interrupts them */
#working:has(.pulse) ~ .composer .send, #thread:has(.msg.live) ~ .composer .send { width:auto; padding:0 12px; font-size:13px; white-space:nowrap; flex:none; }
#working:has(.pulse) ~ .composer .send .up, #thread:has(.msg.live) ~ .composer .send .up { display:none; }
#working:has(.pulse) ~ .composer .send .cutin, #thread:has(.msg.live) ~ .composer .send .cutin { display:inline; }
.files { display:flex; gap:8px; flex-wrap:wrap; align-items:flex-end; margin-top:6px; }
a.file:hover { border-color:var(--accent); color:var(--ink); }
.file .meta { font-size:12px; color:var(--soft); white-space:nowrap; }
.shot { display:block; max-width:100%; border:1px solid var(--line); border-radius:8px; }
.frame { display:block; width:100%; height:calc(100dvh - 110px); border:1px solid var(--line); border-radius:8px; background:#fff; }
.pdf-pages { display:none; }
.pdf-pages .page { display:block; width:100%; height:auto; margin:0 0 8px; border:1px solid var(--line); background:#fff; }
.plain { margin:0; font:12.5px/1.6 var(--mono); white-space:pre-wrap; overflow-wrap:anywhere; }
.pane .ph .btn { margin-left:auto; }
.pane .ph .btn + .x { margin-left:0; }
.pane .ph form.xf { margin-left:auto; }
.file { display:inline-flex; align-items:center; gap:8px; font-size:13px; padding:5px 6px 5px 10px; border:1px solid var(--line); border-radius:8px; color:var(--mid); background:var(--bg); max-width:280px; }
.file span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.file button { border:0; background:none; color:var(--soft); font-size:15px; line-height:1; padding:2px 5px; }
.replying { font-size:12.5px; color:var(--accent); margin-bottom:6px; }
.replying a { color:var(--soft); margin-left:6px; text-decoration:underline; }
.pane.btw .bq { padding:6px 0; border-bottom:1px solid var(--line); }
.pane.btw .msg { padding-left:0; padding-right:0; }
.pane.btw .bqq { white-space:pre-wrap; overflow-wrap:anywhere; }
.pane.btw .wait { font-style:italic; margin:2px 0 0; }
.main.drop::after { content:var(--drop-text, "+"); position:absolute; inset:8px; border:2px dashed var(--accent); border-radius:12px; background:rgba(237,242,250,.93); color:var(--accent); font-weight:700; font-size:16px; display:flex; align-items:center; justify-content:center; pointer-events:none; z-index:5; }

/* the panel: one message in full */
.pane { border-left:1px solid var(--line); display:flex; flex-direction:column; min-height:0; min-width:0; position:relative; }
.grip { position:absolute; left:-4px; top:0; bottom:0; width:8px; cursor:col-resize; z-index:7; touch-action:none; }
.grip:hover, .resizing .grip { background:linear-gradient(to right, transparent 3px, var(--accent) 3px, var(--accent) 5px, transparent 5px); }
.resizing { user-select:none; cursor:col-resize; }
.resizing iframe { pointer-events:none; }
.pane .ph { display:flex; align-items:center; gap:10px; padding:14px 18px; border-bottom:1px solid var(--line); }
.pane .ph b { font-size:16px; font-weight:800; }
.pane .ph .x { margin-left:auto; }
.pane .pb { padding:14px 18px; overflow-y:auto; flex:1; font-size:14px; }
.md { overflow-wrap:anywhere; margin:8px 0; }
.md p { margin:0 0 8px; }
.md .h { font-weight:800; font-size:15px; margin:14px 0 4px; }
.md > :first-child { margin-top:0; }
.md ul, .md ol { margin:0 0 8px; padding-left:20px; }
.md li { margin-bottom:3px; }
.md li.d1 { margin-left:18px; }
.md li.d2 { margin-left:36px; }
.md li.d3 { margin-left:54px; }
.md code { font:12.5px var(--mono); background:var(--hover); border:1px solid var(--line); border-radius:4px; padding:0 4px; }
.md pre.code { font:12.5px/1.6 var(--mono); background:var(--hover); border:1px solid var(--line); border-radius:7px; padding:8px 10px; margin:0 0 8px; white-space:pre-wrap; overflow-wrap:anywhere; }
.icon { display:inline-flex; align-items:center; justify-content:center; width:26px; height:26px; padding:0; border:0; border-radius:6px; background:none; color:var(--soft); cursor:pointer; }
.icon:hover { background:var(--hover); color:var(--ink); }
.icon.done { color:var(--accent); }
.codebox { position:relative; }
.codebox .copy { position:absolute; top:4px; right:4px; background:var(--bg); opacity:.75; }
.codebox .copy:hover { opacity:1; }
/* the right-click menu of a topic, a session and a message (app.js); a submenu opens beside its item */
.ctx { position:fixed; z-index:30; min-width:180px; max-width:min(320px,90vw); max-height:70vh; overflow-y:auto; background:var(--bg); color:var(--ink); border:1px solid var(--line); border-radius:9px; box-shadow:0 6px 20px rgba(0,0,0,.16); padding:5px; font-size:14px; }
.ctx [role=menuitem] { padding:6px 12px; border-radius:6px; cursor:pointer; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; user-select:none; }
.ctx [role=menuitem].on { background:var(--accent-bg); }
.ctx [role=menuitem][aria-disabled] { color:var(--soft); cursor:default; }
.ctx .has-sub { display:flex; gap:16px; }
.ctx .has-sub::after { content:"›"; margin-left:auto; color:var(--soft); }
.ctx hr { border:0; border-top:1px solid var(--line); margin:4px 2px; }
#thread .msg[data-i]:focus { outline:none; }
#thread .msg[data-i]:focus-visible { outline:2px solid var(--accent); outline-offset:-2px; border-radius:6px; }  /* reached by Tab: the menu key opens its menu */
@media (hover:none) {
  .ctx [role=menuitem] { min-height:44px; display:flex; align-items:center; }
  #thread .msg[data-i] { -webkit-touch-callout:none; -webkit-user-select:none; user-select:none; }  /* a long press opens the menu, not the text selection */
  #thread .msg textarea { -webkit-user-select:text; user-select:text; }
}
.editform { margin:4px 0; }
.editform textarea { width:100%; box-sizing:border-box; font:inherit; font-size:14px; padding:7px 9px; border:1px solid var(--field); border-radius:7px; background:var(--bg); color:var(--ink); resize:vertical; }
.editform .acts { display:flex; justify-content:flex-end; gap:2px; }
.msg.editing > div > .body { display:none; }
.md table { border-collapse:collapse; margin:0 0 8px; font-size:13px; display:block; overflow-x:auto; }
.md th, .md td { border:1px solid var(--line); padding:4px 8px; text-align:left; vertical-align:top; }
.md th { font-weight:700; background:var(--hover); }
.md a { color:var(--accent); }
.md blockquote { margin:0 0 8px; padding-left:10px; border-left:3px solid var(--line); color:var(--mid); }
.md hr { border:0; border-top:1px solid var(--line); margin:10px 0; }

/* the handoff picture */
.flow svg { display:block; max-width:100%; height:auto; }
.flow text { font-family:var(--font); }
.flow-head { position:sticky; top:0; z-index:2; background:var(--bg); border-bottom:1px solid var(--line); box-shadow:0 2px 6px rgba(0,0,0,.05); }
.flow-list { display:none; list-style:none; margin:0; padding:0 16px; }
.flow-list li { border-top:1px solid var(--line); color:var(--mid); }
.flow-list li a { display:grid; grid-template-columns:44px minmax(0,1fr); column-gap:8px; padding:7px 0; }
.flow-list li.sel { background:var(--accent-bg); }
.frow { cursor:pointer; }
.frow:hover .hit { fill:var(--hover); }
.flow-list li.me { color:var(--ink); border-top-color:#c9ccd1; }
.flow-list li.need, .flow-list li.need b { color:var(--accent); }
.flow-list .time { font-size:12px; color:var(--soft); grid-row:1 / 3; padding-top:2px; }
.flow-list b { font-size:13px; }

/* the inbox */
.inbox { flex:1; min-height:0; overflow-y:auto; padding:6px 0; }
.grp { font-size:13px; color:var(--soft); padding:12px 20px 4px; }
.grp b { color:var(--ink); }
.inbox .q { padding:8px 14px 8px 20px; border-top:0; }
.inbox .q:hover { background:var(--hover); }
.inbox .q.sel { background:var(--accent-bg); }
.inbox .q .k { font-size:12.5px; font-weight:700; color:var(--accent); min-width:34px; flex:none; }
.older > summary { color:var(--soft); font-size:13px; padding:14px 20px; cursor:pointer; }

@media (min-width:901px) {
  /* the talk, the agents at work, the questions and the input box share one column that stops at about half of a full-screen window */
  .main { --chat-w:820px; }
  .msgs > * { margin-left:max(0px, calc((100% - var(--chat-w)) / 2)); margin-right:max(0px, calc((100% - var(--chat-w)) / 2)); }
  #working > .working, #dock > .dock, .main > .composer, .main > .hint.readonly { margin-left:max(20px, calc((100% - var(--chat-w)) / 2)); margin-right:max(20px, calc((100% - var(--chat-w)) / 2)); }
  .app > .main:only-child .pad { width:100%; max-width:var(--chat-w); margin:0 auto; }
}

@media (max-width:900px) {
  /* the phone, after the Claude Code app: one column fills the screen, the sidebar is a drawer from the left (app.js toggles body.drawer).
     --app-h is the height the keyboard leaves (app.js), env(safe-area-inset-*) the notch and the home indicator. */
  .app, .app.panel { display:block; height:auto; overflow:visible; }
  .main, .pane { display:none; }
  .page-home .main, .page-inbox .main, .page-search .main, .page-main .main, .page-pane .pane { display:flex; height:var(--app-h, 100dvh); }
  .side { position:fixed; top:0; bottom:0; left:0; width:min(84vw, 320px); z-index:30; transform:translateX(-100%); visibility:hidden;
    transition:transform .2s ease, visibility .2s; padding-left:max(8px, env(safe-area-inset-left)); padding-bottom:calc(14px + env(safe-area-inset-bottom)); box-shadow:4px 0 24px rgba(0,0,0,.3); }
  .drawer .side { transform:none; visibility:visible; }
  .drawer .app::after { content:""; position:fixed; inset:0; background:rgba(0,0,0,.4); z-index:29; cursor:pointer; }  /* cursor: iOS Safari passes on taps only on what looks tappable */
  .side .search { display:none; }
  .pane { border:0; }
  .frame.pdf { display:none; }
  .pdf-pages { display:block; }
  .grip { display:none; }
  .side { padding-top:calc(14px + env(safe-area-inset-top)); }
  .side .it { min-height:44px; padding-top:0; padding-bottom:0; }
  .side .it .nm { line-height:44px; }  /* the whole row is the link, not just its words */
  .side .fold { width:36px; margin-left:-10px; }  /* a thumb-sized target beside the topic's link */
  .side .new { padding:10px 14px; }
  .side .add summary { padding:12px 10px; }
  select { min-height:44px; }
  .head .menu-btn { display:flex; align-items:center; justify-content:flex-start; width:40px; height:44px; padding:0; border:0; background:none; color:var(--mid); float:left; position:relative; }
  body:has(.side a[href="/"] .badge) .head .menu-btn::after { content:""; position:absolute; top:9px; left:17px; width:9px; height:9px; border-radius:50%; background:var(--accent); box-shadow:0 0 0 2px var(--bg); }  /* something waits in the inbox: the sidebar's own badge, so it follows its updates */
  .head { padding:calc(10px + env(safe-area-inset-top)) 14px 0; }
  .pane .ph { padding-top:calc(14px + env(safe-area-inset-top)); }
  .starbtn { min-width:44px; min-height:44px; }
  .tabs { margin-top:0; }
  .tab { padding:12px 0; }
  .tabs .right, .q .who { display:none; }
  .msg { padding:7px 14px; }
  .dock, .composer { margin-left:10px; margin-right:10px; }
  .composer { margin-bottom:calc(10px + env(safe-area-inset-bottom)); }
  .composer textarea, input:not([type]), input[type=text], select { font-size:16px; }  /* under 16px iOS zooms in on focus */
  .working { margin:0 10px; }
  #working:has(~ #dock .dock) .working { display:none; }  /* a question waits: the cards give way to it (the clock is counted from the start, so it is right when they return) */
  .dock { max-height:calc(var(--app-h, 100dvh) * .21); }  /* the questions scroll in their own box: the talk keeps over half the screen */
  .composer textarea { max-height:calc(var(--app-h, 100dvh) * .2); }
  .q { flex-wrap:wrap; }
  .q .t { flex:1 1 0; min-width:0; order:-2; margin:0; }
  .q .acts:last-child, .q > .x { order:-1; flex:none; }
  .q .acts:has(.opt) { flex:1 1 100%; flex-wrap:wrap; }
  .q .opt { white-space:normal; text-align:left; }
  .btn:not([hidden]):not(.cut) { min-height:44px; display:inline-flex; align-items:center; justify-content:center; }
  #working:has(.pulse) ~ .composer .cut,
  #thread:has(.msg.live) ~ .composer .cut { min-height:44px; display:inline-flex; align-items:center; }
  .q .x, .pane .x { min-width:44px; min-height:44px; }
  .composer .bar .btn.txt:not([hidden]), .composer .bar label { min-height:44px; display:inline-flex; align-items:center; gap:6px; }
  .composer .bar input[type=checkbox] { margin:0; }
  .composer:has(.send .cutin) .bar { gap:0; }  /* two worded buttons share the line with the rest: no room is spent between them */
  .composer .bar .btn { white-space:nowrap; }
  .composer .bar .cut, .composer .bar label { padding-left:6px; padding-right:6px; }
  .composer .bar { flex-wrap:wrap; justify-content:flex-end; }  /* wider letters than usual: the buttons take a second line before one leaves the box */
  .send, .stop { width:44px; height:44px; border-radius:10px; font-size:18px; }
  .box { margin-left:14px; margin-right:14px; }
  .flow-wide { display:none; }
  .flow-list { display:block; padding-bottom:env(safe-area-inset-bottom); }
}

@media (max-width:400px) {  /* a narrow phone: less room inside the worded buttons, so they still share one line */
  .composer:has(.send .cutin) .bar .btn.txt:not([hidden]), .composer:has(.send .cutin) .bar label, .composer:has(.send .cutin) .bar .cut { padding-left:3px; padding-right:3px; font-size:12px; }
  #working:has(.pulse) ~ .composer .send, #thread:has(.msg.live) ~ .composer .send { padding:0 8px; font-size:12px; }
}
"""
