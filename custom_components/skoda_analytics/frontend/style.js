// Styles of the page. Surfaces and text follow the theme of Home Assistant;
// the two data colours are fixed and checked in light and dark (LOG-09).

export const CSS = `
:host{display:block;min-height:100vh;--ink:var(--primary-text-color,#191919);--ink2:var(--secondary-text-color,#666);
--card:var(--ha-card-background,var(--card-background-color,#fff));--page:var(--primary-background-color,#f9f9f9);
--grid:var(--divider-color,#e0e0e0);--trip:#257de0;--charge:#00a383;--other:#8a8a8a;--good:#0a8a1c;--warn:#fbb315;--bad:#c62828;
--wash:color-mix(in srgb,var(--trip) 10%,transparent);
color-scheme:light;background:var(--page);color:var(--ink);font:15px/1.45 var(--ha-font-family-body,Roboto,"Segoe UI",system-ui,sans-serif)}
:host([dark]){color-scheme:dark;--trip:#338ced;--charge:#00a888;--other:#9a9a9a;--good:#22a83a;--bad:#ef5350}
*{box-sizing:border-box}
button,select,input,textarea{font:inherit;color:inherit;background:none;border:0}
button,select{cursor:pointer}button[aria-disabled=true]{cursor:default}
button:focus-visible,select:focus-visible,input:focus-visible,textarea:focus-visible,[tabindex]:focus-visible{outline:2px solid var(--trip);outline-offset:2px;border-radius:6px}
header{position:sticky;top:0;padding-top:var(--safe-area-inset-top,0px);z-index:5;background:var(--app-header-background-color,var(--card));color:var(--app-header-text-color,var(--ink));border-bottom:1px solid var(--grid)}
header :focus-visible{outline-color:currentColor}
.bar{max-width:1040px;margin:auto;padding:8px 16px 0}
.title{display:flex;align-items:center;gap:8px;min-height:40px}
h1{font-size:19px;margin:0;font-weight:600;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.menu{width:40px;height:40px;margin-left:-8px;padding:10px;border-radius:50%}
.menu i{display:block;height:2px;background:currentColor;margin:0 0 5px}.menu i:last-child{margin:0}
header select{min-height:40px;max-width:45%;border:1px solid currentColor;border-radius:8px;padding:4px 8px}
option{color:#191919;background:#fff}
nav{display:flex;gap:4px;overflow-x:auto;scrollbar-width:none}
nav button{padding:10px 12px;min-height:44px;border-bottom:3px solid transparent;white-space:nowrap}
nav button[aria-current=page]{border-color:currentColor;font-weight:600}
main{max-width:1040px;margin:auto;padding:16px;display:grid;gap:16px;grid-template-columns:minmax(0,1fr)}
main[aria-busy=true]{cursor:progress}
.card{background:var(--card);border:1px solid var(--grid);border-radius:12px;padding:16px;min-width:0}
.banner{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
h2{font-size:16px;margin:0;font-weight:600}
.sub{color:var(--ink2);font-size:13px;margin:2px 0 0}
.head{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;margin-bottom:12px}
.link{color:var(--ink2);text-decoration:underline;font-size:13px;padding:4px 8px;min-height:40px;white-space:nowrap}
.head .link{margin:-8px -8px 0 0}.state+.link{margin-left:-8px}
.filters{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.seg{display:flex;border:1px solid var(--grid);border-radius:8px;background:var(--card);overflow:hidden}
.seg button{padding:8px 12px;min-height:42px}
.seg button:focus-visible{outline-offset:-3px}
.seg button[aria-pressed=true]{background:var(--wash);font-weight:600}
.nav{display:flex;align-items:center;gap:8px}
.step{border:1px solid var(--grid);border-radius:8px;background:var(--card);min-width:42px;min-height:42px}
.step:disabled{opacity:.35;cursor:default}
.period{font-weight:600;min-width:11em;text-align:center}.tile .d+.d{margin-top:2px}main>.filters+.sub,main>.sub+.sub{margin-top:-8px}
.root .figures .row{grid-template-columns:minmax(0,1fr) fit-content(60%) 20px}.figures .row .s{display:block}.figures .row b{white-space:nowrap}.figures .sub+div{margin-top:8px}.d .tag,.s .tag{display:inline-block}.groups .link{padding:4px 0;font-size:14px;color:var(--ink);white-space:normal;text-align:left}.groups td:nth-child(2),.groups .line{white-space:nowrap}.groups td:first-child{min-width:104px}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.tile .v{font-size:28px;font-weight:600;line-height:1.25;overflow-wrap:anywhere}
.tile .v small{font-size:14px;font-weight:400;color:var(--ink2)}
.over{margin-bottom:-6px}main>.tags{margin-top:-8px}
.row .e{display:block;color:var(--ink);font-size:14px}
.tile .state{padding:4px 0 0;font-size:13px}td .sub{margin:0;min-width:58px}
.tile .l,.tile .d{color:var(--ink2);font-size:13px;hyphens:auto;overflow-wrap:anywhere}
svg{display:block;width:100%;height:auto;overflow:visible}
svg text{fill:var(--ink2);font-size:12px;font-variant-numeric:tabular-nums}
svg .line{fill:none;stroke:var(--trip);stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}
svg .point{fill:var(--trip)}svg .whisker{stroke:var(--trip);stroke-width:1.5;opacity:.85}
svg .best{fill:var(--ink);font-weight:600}
.legend{display:flex;gap:4px 16px;flex-wrap:wrap;color:var(--ink2);font-size:13px;margin-bottom:8px}
.legend i{display:inline-block;width:14px;height:10px;border-radius:3px;margin-right:6px}
svg .mean{stroke:var(--ink);stroke-width:2;stroke-dasharray:4 2.5}.legend .mean{width:16px;height:0;border-top:2px dashed var(--ink);border-radius:0;vertical-align:middle}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px}
th{color:var(--ink2);font-weight:500;text-align:left}th,td{padding:7px 8px;border-bottom:1px solid var(--grid)}
.n{text-align:right}.scroll{overflow-x:auto}
.day{border-top:1px solid var(--grid);padding:12px 0}
.dayhead{display:flex;justify-content:space-between;gap:8px;font-weight:600}
.dayhead span:last-child{color:var(--ink2);font-weight:400;white-space:nowrap}
.track{position:relative;height:22px;margin:8px 0 2px;background:linear-gradient(var(--grid),var(--grid)) center/100% 1px no-repeat}
.track i{position:absolute;top:4px;height:14px;border-radius:4px;min-width:3px}
.trip{background:var(--trip)}.charge{background:var(--charge)}.other{background:var(--other)}
.maybe{opacity:.35}
.hours{position:relative;height:16px;color:var(--ink2);font-size:11px;font-variant-numeric:tabular-nums}
.hours span{position:absolute;transform:translateX(-50%);white-space:nowrap}
.hours span:first-child{transform:none}.hours span:last-child{transform:translateX(-100%)}
.row{display:grid;grid-template-columns:1.6fr .6fr 1fr 20px;gap:4px 8px;width:100%;text-align:left;padding:10px 8px;border-radius:8px;align-items:center;min-height:44px}
.row:hover{background:var(--wash)}.row b{font-weight:600}.row .s{color:var(--ink2);font-size:13px}
.tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:3px}
.tag{border:1px solid var(--grid);border-radius:10px;padding:0 8px;font-size:12px;color:var(--ink2);font-weight:400}
.chev{color:var(--ink2);transition:transform .15s;justify-self:center}.row[aria-expanded=true] .chev{transform:rotate(90deg)}
dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 16px;margin:4px 8px 12px;padding:12px;background:var(--page);border-radius:8px;font-size:14px}
dt{color:var(--ink2)}dd{margin:0}
.soc{display:block;position:relative;height:10px;border-radius:5px;border:1px solid var(--grid);margin-top:6px}
.soc i{position:absolute;height:8px;border-radius:4px}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.state{display:flex;gap:10px;align-items:flex-start;padding:8px 0}
.dot{width:20px;height:20px;border-radius:50%;color:#fff;font-size:13px;line-height:20px;text-align:center;flex:none;font-weight:700}
.dot.good{background:var(--good)}.dot.warn{background:var(--warn);color:#191919}:host([dark]) .dot{color:#191919}.dot.bad{background:var(--bad)}.dot.info{background:var(--other);color:#191919}
.more{justify-self:center;border:1px solid var(--grid);border-radius:8px;padding:8px 16px;min-height:42px;margin:8px auto 0;display:block}
.tip{position:fixed;z-index:9;pointer-events:none;background:var(--card);color:var(--ink);border:1px solid var(--grid);box-shadow:0 4px 16px rgba(0,0,0,.25);border-radius:8px;padding:8px 10px;font-size:13px}
.tip{white-space:pre-line;max-width:min(340px,calc(100vw - 16px))}.tip b{display:block;font-size:15px}
.small .filters .seg,.small .nav{width:100%}.small .seg button{flex:1}.small .nav{justify-content:space-between}
.small .period{min-width:0}
.small .tiles{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.small .two{grid-template-columns:minmax(0,1fr)}
.small .tile .v{font-size:22px}.small main{padding:12px}.small .card{padding:12px}.small .bar{padding:4px 8px 0}.small .menu{margin-left:0}
.small nav button{padding:10px 8px}
.small .row{grid-template-columns:minmax(0,1fr) auto 18px}.small .row .opt{grid-column:1/3;grid-row:2}
.small dl{grid-template-columns:minmax(0,1fr);gap:2px}.small dd{margin-bottom:8px}
.root{display:flex;flex-direction:column;min-height:100vh}.page{flex:1}
.area{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.tools,.acts,.choice{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.tools{margin-bottom:12px}.tools .end{margin-left:auto}
.tools select,.filters select,.act{border:1px solid var(--grid);border-radius:8px;padding:8px 12px;min-height:42px;min-width:42px;max-width:100%;background:var(--card);text-align:left;overflow-wrap:anywhere}
.act[aria-pressed=true]{background:var(--wash);border-color:var(--trip);font-weight:600}
.act.main{border-color:var(--trip);font-weight:600}.act[aria-disabled=true]{border-style:dashed}
.switch{display:flex;align-items:center;gap:8px;min-height:42px;padding:4px 0;text-align:left}
.switch i{flex:none;width:36px;height:20px;border-radius:10px;border:2px solid var(--ink2);position:relative}
.switch i::after{content:"";position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;background:var(--ink2);transition:left .15s}
.switch[aria-checked=true] i{border-color:var(--trip);background:var(--wash)}.switch[aria-checked=true] i::after{left:18px;background:var(--trip)}
.open{padding:0 8px 12px;display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}.open dl{margin:4px 0 0}
.choice .l,.field label{color:var(--ink2);font-size:14px}
.text{margin:0;white-space:pre-line;overflow-wrap:anywhere}
.form{display:grid;gap:12px;grid-template-columns:minmax(0,1fr);padding:12px;border:1px solid var(--trip);border-radius:8px}
.field{display:grid;gap:4px;min-width:0}.value{display:flex;align-items:center;gap:8px;min-width:0}
.field input,.field textarea,.field select{flex:1;min-width:0;width:100%;min-height:44px;padding:8px 10px;border:1px solid var(--ink2);border-radius:8px;background:var(--card);font-size:16px}
.field textarea{resize:vertical;min-height:88px}.field :is(input,textarea):read-only{border-style:dashed}
.field [aria-invalid=true]{border-color:var(--bad);border-width:2px}
.problem{margin:0;font-weight:600}.problem:empty,.form .sub:empty{display:none}.problem:not(:empty)::before{content:"! "}
.pick{grid-template-columns:24px 1.6fr .6fr 1fr}.small .pick{grid-template-columns:24px minmax(0,1fr) auto}.small .pick .opt{grid-column:2/4}
.box{width:20px;height:20px;border:2px solid var(--ink2);border-radius:4px;text-align:center;font-size:14px;line-height:16px;font-weight:700}
.box.on{border-color:var(--trip);background:var(--trip);color:#fff}.box.on::after{content:"✓"}:host([dark]) .box.on{color:#191919}
.group{display:flex;flex-wrap:wrap;gap:2px 12px;padding:10px 8px 2px;font-size:14px;color:var(--ink2)}.group b{color:var(--ink);font-weight:600}
.part{margin-left:8px;border-left:3px solid var(--trip)}
.item{display:flex;flex-wrap:wrap;gap:8px 16px;justify-content:space-between;padding:12px 0;border-bottom:1px solid var(--grid)}
.item>div:first-child{flex:1 1 200px;min-width:0;overflow-wrap:anywhere}.item .form{margin-top:8px}.item b{font-weight:600}
.item+.acts,.item+.form,h2+.acts,.form+.acts{margin-top:12px}.reason{margin:2px 0 0;font-size:14px}
.foot{position:sticky;bottom:0;z-index:4;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;padding:10px 16px calc(10px + var(--safe-area-inset-bottom,0px));background:var(--card);border-top:1px solid var(--grid);box-shadow:0 -2px 8px rgba(0,0,0,.15)}
.foot[hidden]{display:none}.foot p{margin:0;flex:1 1 180px;max-height:25vh;overflow:auto;white-space:pre-line;overflow-wrap:anywhere}
.voice{position:absolute;width:1px;height:1px;margin:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.foot .acts{max-height:35vh;overflow:auto;padding:2px}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
`;
