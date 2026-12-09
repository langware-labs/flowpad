"""Write a timeline chart as ONE self-contained HTML file.

Usage: python3 -I export_html.py <chart folder> [--out <file.html>]

Reads timeline.json: lanes (rows, top to bottom), phases (bands across every lane) and events (each on
one lane at one time; with `seconds`, a bar). Time runs left to right from `start`. A stretch of 60 s or
more with nothing on any lane is drawn as an idle band. Uses chartit's shared page (export_page.py):
same header, Diagram / Table, zoom, themes. Prints one JSON line. Standard library only.
"""

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path

_here = Path(__file__).resolve()
_spec = importlib.util.spec_from_file_location("export_page", _here.parents[1] / "export_page.py")
shared = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shared)
_spec = importlib.util.spec_from_file_location("check_timeline", _here.parent / "check_timeline.py")
_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_check)
text, esc = shared.text, shared.esc

SOURCE = "timeline.json"
LEFT, M, PH, AX, LANE, GAP_IDLE = 150, 24, 30, 34, 70, 60  # lane names, margin, phase row, axis row, lane height, idle threshold (s)
ANN = 300  # the annotation strip under the lanes, where a selected lane spells out its events
TRACKS = 3  # dots that would touch step down into up to three tracks of their lane

LIGHT = {**shared.LIGHT, "--l-person": "#7c5cd6", "--l-agent": "#2a78d6", "--l-tool": "#2f9e5b",
         "--l-model": "#e07a1f", "--l-system": "#52514e", "--bad": "#d1242f", "--slow": "#c76a00",
         "--band": "#f7f6f3", "--band2": "#efeee9", "--idle": "#e8e7e2"}
DARK = {**shared.DARK, "--l-person": "#9a80ee", "--l-agent": "#3987e5", "--l-tool": "#3fb672",
        "--l-model": "#f0913a", "--l-system": "#a3a29b", "--bad": "#f2545b", "--slow": "#e89a3c",
        "--band": "#171716", "--band2": "#1f1f1d", "--idle": "#2a2a27"}


def clock(sec: float) -> str:
    sec = int(round(sec))
    h, rest = divmod(sec, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def read(folder: Path) -> dict:
    data = shared.read_json(folder, SOURCE)
    start = _check.parse_start(data.get("start"))
    lanes = [{"id": l["id"], "label": text(l.get("label")) or l["id"], "kind": l.get("kind") or "system",
              "note": text(l.get("note"))} for l in data.get("lanes") or []]
    known = {l["id"] for l in lanes}
    events = []
    for e in data.get("events") or []:
        if e.get("lane") not in known:
            continue
        t = _check.seconds_from(e.get("at"), start)
        events.append({"t": t, "lane": e["lane"], "label": text(e.get("label")), "kind": e.get("kind") or "action",
                       "seconds": float(e.get("seconds") or 0), "status": e.get("status") or "", "note": text(e.get("note"))})
    events.sort(key=lambda e: e["t"])
    phases = [{"label": text(p.get("label")), "from": _check.seconds_from(p["from"], start),
               "to": _check.seconds_from(p["to"], start), "note": text(p.get("note"))} for p in data.get("phases") or []]
    return {**shared.heading(folder, data), "start": start, "lanes": lanes, "events": events, "phases": phases}


def idle(events: list[dict], people: set[str]) -> list[tuple[float, float]]:
    """Silences: GAP_IDLE seconds or more with nothing on any lane, ended by the system, not by a person.
    A gap a person ends is them reading, watching or thinking; one the system ends is them waiting on it."""
    gaps, edge = [], None
    for e in events:
        if edge is not None and e["t"] - edge >= GAP_IDLE and e["lane"] not in people:
            gaps.append((edge, e["t"]))
        edge = max(edge or 0, e["t"] + e["seconds"])
    return gaps


def render(value: dict) -> str:
    events, lanes, phases = value["events"], value["lanes"], value["phases"]
    end = max([e["t"] + e["seconds"] for e in events] + [p["to"] for p in phases])
    span = max(end, 60)
    width = max(1100, min(2200, span * 0.6))
    k = width / span
    W, H = LEFT + width + M * 2, PH + AX + LANE * len(lanes) + ANN + M
    x = lambda t: LEFT + M + t * k  # noqa: E731
    row = {l["id"]: i for i, l in enumerate(lanes)}
    lane_y = lambda i: PH + AX + i * LANE  # noqa: E731
    out: list[str] = []

    for i, p in enumerate(phases):  # stages: alternating bands with their name on top
        x0, x1 = x(p["from"]), x(p["to"])
        out.append(f'<rect x="{x0:.1f}" y="0" width="{x1 - x0:.1f}" height="{H - M - ANN}" fill="var(--{"band" if i % 2 else "band2"})"/>')
    people = {l["id"] for l in lanes if l["kind"] == "person"}
    gaps = idle(events, people)
    for a, b in gaps:  # idle: nothing on any lane for a minute or more
        out.append(f'<rect x="{x(a):.1f}" y="{PH + AX}" width="{x(b) - x(a):.1f}" height="{LANE * len(lanes)}" fill="var(--idle)" opacity=".7" data-tip="{esc(json.dumps({"b": "Silent " + clock(b - a), "k": clock(a) + " – " + clock(b), "n": "Nothing happened on any lane, and the system, not a person, broke the silence: someone was waiting on it."}))}"/>')
        out.append(f'<text x="{(x(a) + x(b)) / 2:.1f}" y="{PH + AX + 12}" class="idle">silent {clock(b - a)}</text>')
    for i, lane in enumerate(lanes):  # lanes: a hairline under each, its name on the left
        y = lane_y(i)
        out.append(f'<rect x="0" y="{y:.1f}" width="{W}" height="{LANE}" class="pick" data-pick="{esc(lane["id"])}"/>')
        out.append(f'<line x1="0" x2="{W}" y1="{y + LANE:.1f}" y2="{y + LANE:.1f}" class="lane"/>')

    last: dict[tuple[str, int], float] = {}
    notes: list[dict] = []
    for n, e in enumerate(events, 1):
        i = row[e["lane"]]
        colour = {"problem": "var(--bad)", "slow": "var(--slow)"}.get(e["status"], f"var(--l-{lanes[i]['kind']})")
        x0 = x(e["t"])
        track = next((tr for tr in range(TRACKS) if x0 - last.get((e["lane"], tr), -1e9) > 12), n % TRACKS)
        last[(e["lane"], track)] = x0 + e["seconds"] * k
        cy = lane_y(i) + 18 + track * 17
        notes.append({"n": n, "lane": e["lane"], "x": round(x0, 1), "y": round(cy, 1), "c": colour, "l": e["label"],
                      "bad": e["status"] == "problem"})
        tip = esc(json.dumps({"b": f"{n}. {e['label']}", "k": f"{clock(e['t'])}" + (f" · {clock(e['seconds'])}" if e["seconds"] else "") + f" · {lanes[i]['label']}" + (f" · {e['status']}" if e["status"] else ""), "n": e["note"]}))
        if e["kind"] == "milestone":
            out.append(f'<g data-lane="{esc(e["lane"])}"><path d="M{x0:.1f} {cy - 7:.1f}l7 7-7 7-7-7z" fill="{colour}" data-tip="{tip}"/></g>')
        elif e["seconds"] and e["kind"] in ("work", "wait"):
            w = max(3, e["seconds"] * k)
            fill = f'url(#hatch)" stroke="{colour}' if e["kind"] == "wait" else colour
            out.append(f'<g data-lane="{esc(e["lane"])}"><rect x="{x0:.1f}" y="{cy - 6:.1f}" width="{w:.1f}" height="12" rx="3" fill="{fill}" data-tip="{tip}"/></g>')
            if w > 60:
                out.append(f'<text x="{x0 + 5:.1f}" y="{cy + 4:.1f}" class="bl">{esc(shared.wrap(e["label"], int(w / 6.5), 1)[0])}</text>')
        else:
            hollow = e["kind"] == "reply"
            out.append(f'<g data-lane="{esc(e["lane"])}"><circle cx="{x0:.1f}" cy="{cy:.1f}" r="5" fill="{"var(--surface-1)" if hollow else colour}" stroke="{colour}" stroke-width="2" data-tip="{tip}"/></g>')
        if e["status"] == "problem":
            out.append(f'<text x="{x0:.1f}" y="{cy - 9:.1f}" class="bang">!</text>')

    rows = "".join(
        f'<tr><td>{n}</td><td>{clock(e["t"])}</td><td>{(value["start"] + timedelta(seconds=e["t"])).strftime("%H:%M:%S")}</td>'
        f'<td>{esc(lanes[row[e["lane"]]]["label"])}</td><td>{esc(e["label"])}</td><td>{esc(e["kind"])}</td>'
        f'<td>{clock(e["seconds"]) if e["seconds"] else ""}</td><td>{esc(e["status"])}</td><td>{esc(e["note"])}</td></tr>'
        for n, e in enumerate(events, 1))
    problems = sum(e["status"] == "problem" for e in events)
    summary = f"{len(events)} events · {len(lanes)} lanes · {clock(end)} long · {len(gaps)} silences · {problems} problems"
    page = shared.page(TEMPLATE)
    return shared.fill(page, value, LIGHT, DARK, {
        "__SUMMARY__": esc(summary), "__W__": f"{W:.0f}", "__H__": f"{H:.0f}", "__SVG__": "".join(out)
        + '<g id="grid"></g><g id="side"></g><g id="head"></g><g id="foot"></g>', "__ROWS__": rows,
        "__FRAME__": json.dumps({"k": k, "x0": LEFT + M, "span": span, "start": value["start"].timestamp(),
                                 "lanes": [{"id": l["id"], "label": l["label"], "kind": l["kind"], "y": PH + AX + i * LANE + LANE / 2} for i, l in enumerate(lanes)],
                                 "phases": [{"label": p["label"], "a": x(p["from"]), "b": x(p["to"])} for p in phases],
                                 "top": PH + AX, "bottom": PH + AX + LANE * len(lanes)}, ensure_ascii=False).replace("</", "<\\/"),
        "__NOTES__": json.dumps(notes, ensure_ascii=False).replace("</", "<\\/"), "__ANNY__": f"{PH + AX + LANE * len(lanes) + 18}"})


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
__THEME__
__SHELL_CSS__
.ph{font-weight:600;fill:var(--text-secondary)}
.ax{font-weight:600;fill:var(--text-primary);text-anchor:middle}.ax.wall{font-weight:500;fill:var(--text-muted)}.edge{stroke:var(--hairline-strong)}
.tick{stroke:var(--hairline);stroke-dasharray:2 3}.lane{stroke:var(--hairline)}
.ln{font-weight:600;cursor:pointer}.ln.on{font-weight:700}.tg{cursor:pointer}
.bl{font-size:10px;fill:#fff;pointer-events:none}
.idle{font-size:10px;fill:var(--text-muted);text-anchor:middle}
.bang{font-size:12px;font-weight:700;fill:var(--bad);text-anchor:middle}
[data-tip]{cursor:default}
.pinbg{fill:var(--surface-1)}
.pick{fill:transparent;cursor:pointer}.pick:hover{fill:var(--surface-2);opacity:.5}
svg.picked g[data-lane]:not(.on){opacity:.18}
.an text{font-weight:500}.an line{stroke-width:1}.an .hint{fill:var(--text-muted);font-size:12px}
</style></head><body><div class="page">
__HEADER__
<div class="canvas">__ZOOM__
<svg id="svg" xmlns="http://www.w3.org/2000/svg"><defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="var(--surface-1)"/><line x1="0" y1="0" x2="0" y2="6" stroke="var(--text-muted)" stroke-width="2"/></pattern></defs>__SVG__</svg></div>
<div class="tablebox"><table><thead><tr><th>#</th><th>From start</th><th>Clock</th><th>Lane</th><th>What</th><th>Kind</th><th>Took</th><th>Status</th><th>Note</th></tr></thead><tbody>__ROWS__</tbody></table></div>
</div><div id="tip"></div>
<script>
const W=__W__,H=__H__,NS='http://www.w3.org/2000/svg';
__SHELL_JS__
svg.addEventListener('mousemove',e=>{const t=e.target.closest('[data-tip]');if(!t||drag){tip.style.display='none';return}
  const d=JSON.parse(t.dataset.tip);tip.innerHTML='<b>'+esc(d.b)+'</b><span class="k">'+esc(d.k||'')+'</span>'+(d.n?'<span class="n">'+esc(d.n)+'</span>':'');
  tip.style.display='block';tip.style.left=Math.min(e.clientX+14,innerWidth-340)+'px';tip.style.top=(e.clientY+14)+'px'});
svg.addEventListener('mouseleave',()=>tip.style.display='none');
// Pick a lane: its events stand out, and each gets a leader line and its label in the strip below, in the lane's colour.
const NOTES=__NOTES__,ANNY=__ANNY__;
const an=document.createElementNS(NS,'g');an.setAttribute('class','an');svg.appendChild(an);
const mk=(g,tag,at,txt)=>{const e=document.createElementNS(NS,tag);for(const a in at)e.setAttribute(a,at[a]);if(txt!==undefined)e.textContent=txt;g.appendChild(e);return e},el=(tag,at,txt)=>mk(an,tag,at,txt);
// picked: the lanes toggled on (any number); hovered: the lane under the pointer, previewed. redraw: the frame, once it exists.
const picked=new Set();let hovered=null,redraw=()=>{};
const shown=()=>new Set(hovered?[...picked,hovered]:picked);
const hint=()=>{an.innerHTML='';el('text',{x:24,y:ANNY+8,class:'hint'},'Hover a lane to see its events here; click to keep them.')};
let PX=1;  // drawing units per screen pixel, set by the frame on every zoom
const layAnn=()=>{an.innerHTML='';const on=shown();if(!on.size)return hint();
  // Fixed size on screen; each label measured, then put on the highest row where it touches nothing.
  const rows=[],GAP=8*PX,STEP=22*PX;
  for(const n of NOTES.filter(n=>on.has(n.lane))){
    const t=el('text',{x:n.x+6*PX,y:0,fill:n.c,'font-size':12*PX},(n.bad?'! ':'')+n.n+'. '+n.l),w=t.getComputedTextLength()+10*PX;
    let lv=rows.findIndex(end=>end<n.x-GAP);if(lv<0)lv=rows.length;rows[lv]=n.x+w;
    const y=ANNY+12*PX+lv*STEP;t.setAttribute('y',y+4*PX);
    an.insertBefore(el('line',{x1:n.x,x2:n.x,y1:n.y+7,y2:y-4*PX,stroke:n.c,'stroke-width':PX,'stroke-dasharray':n.bad?`${3*PX} ${2*PX}`:''}),t);
    an.insertBefore(el('circle',{cx:n.x,cy:y,r:3*PX,fill:n.c}),t)}};
const show=()=>{const on=shown();svg.classList.toggle('picked',on.size>0);
  svg.querySelectorAll('g[data-lane]').forEach(g=>g.classList.toggle('on',on.has(g.dataset.lane)));layAnn()};
const pick=id=>{picked.has(id)?picked.delete(id):picked.add(id);redraw();show()};
const laneAt=e=>document.elementsFromPoint(e.clientX,e.clientY).map(n=>n.closest&&n.closest('[data-pick]')).find(Boolean)?.dataset.pick||null;
const hover=id=>{if(id!==hovered){hovered=id;redraw();show()}};
// Hovering anywhere on a lane (its name or its row) previews its annotations, on top of the lanes toggled on.
let hq=null;svg.addEventListener('mousemove',e=>{if(!hq)requestAnimationFrame(()=>{hover(drag?null:laneAt(hq));hq=null});hq=e});
svg.addEventListener('mouseleave',()=>hover(null));
// A click picks the lane under the pointer. Pan holds pointer capture, so the click's own target is the svg:
// look up what is really under the pointer, and ignore a click that ended a drag.
let down=null;
svg.addEventListener('pointerdown',e=>{down={x:e.clientX,y:e.clientY}},true);
svg.addEventListener('click',e=>{if(down&&Math.abs(e.clientX-down.x)+Math.abs(e.clientY-down.y)>4)return;
  const id=laneAt(e);if(id)pick(id)});
// The frame: drawn again on every zoom and pan, at a fixed size on screen.
// Top and bottom edges: the time scale, its step chosen for the zoom. Left edge: the lane names.
const F=__FRAME__,grid=document.getElementById('grid'),headG=document.getElementById('head'),sideG=document.getElementById('side'),footG=document.getElementById('foot');
const STEPS=[1,5,10,15,30,60,120,300,600,900,1800,3600];
const fmt=t=>{t=Math.round(t);const h=Math.floor(t/3600),m=Math.floor(t%3600/60),s=t%60;return (h?h+':'+String(m).padStart(2,'0'):m)+':'+String(s).padStart(2,'0')};
const wall=t=>new Date((F.start+t)*1000).toISOString().slice(11,16);
const frame=()=>{const r=svg.getBoundingClientRect(),m=svg.getScreenCTM();if(!r.width||!m)return;
  // What is on screen, in drawing units: the viewBox is letterboxed into the canvas, so map the canvas itself.
  const inv=m.inverse(),P=(x,y)=>new DOMPoint(x,y).matrixTransform(inv),p0=P(r.left,r.top),p1=P(r.right,r.bottom);
  const b={x:p0.x,y:p0.y,width:p1.x-p0.x,height:p1.y-p0.y},px=b.width/r.width;  // drawing units per screen pixel
  if(Math.abs(px-PX)>1e-9){PX=px;layAnn()}
  for(const g of [grid,headG,sideG,footG])g.innerHTML='';
  const TH=66*px,BH=46*px,SW=170*px,left=b.x+SW;
  const step=STEPS.find(s=>s*F.k/px>=170)||3600,minor=[...STEPS].reverse().find(s=>s<step&&step%s===0&&s*F.k/px>=14);
  const t0=Math.max(0,Math.floor(((left-F.x0)/F.k)/step)*step),t1=(b.x+b.width-F.x0)/F.k;
  mk(headG,'rect',{x:b.x,y:b.y,width:b.width,height:TH,class:'pinbg'});mk(headG,'line',{x1:b.x,x2:b.x+b.width,y1:b.y+TH,y2:b.y+TH,class:'edge'});
  mk(footG,'rect',{x:b.x,y:b.y+b.height-BH,width:b.width,height:BH,class:'pinbg'});mk(footG,'line',{x1:b.x,x2:b.x+b.width,y1:b.y+b.height-BH,y2:b.y+b.height-BH,class:'edge'});
  for(const p of F.phases){const a=Math.max(p.a,left+6*px);if(a<p.b-40*px&&p.b>left&&p.a<b.x+b.width)
    mk(headG,'text',{x:a+4*px,y:b.y+15*px,class:'ph','font-size':12*px},p.label)}
  if(minor)for(let t=t0;t<=Math.min(t1,F.span+step);t+=minor){const x=F.x0+t*F.k;if(x<left||t%step===0)continue;
    for(const [g,y,len] of [[headG,b.y+TH,-4],[footG,b.y+b.height-BH,4]])mk(g,'line',{x1:x,x2:x,y1:y,y2:y+len*px,class:'edge','stroke-width':px})}
  for(let t=t0;t<=Math.min(t1,F.span+step);t+=step){const x=F.x0+t*F.k;if(x<left)continue;
    mk(grid,'line',{x1:x,x2:x,y1:F.top,y2:F.bottom,class:'tick','stroke-width':px});
    for(const [g,y,len] of [[headG,b.y+TH,-9],[footG,b.y+b.height-BH,9]])mk(g,'line',{x1:x,x2:x,y1:y,y2:y+len*px,class:'edge','stroke-width':px});
    // One time per tick, centred on it: the clock time, and under it the time from the start.
    const lab=(g,y)=>{mk(g,'text',{x:x,y:y,class:'ax','font-size':15*px},wall(t));mk(g,'text',{x:x,y:y+14*px,class:'ax wall','font-size':11*px},t?'+'+fmt(t):'start')};
    lab(headG,b.y+TH-26*px);lab(footG,b.y+b.height-BH+25*px)}
  mk(sideG,'rect',{x:b.x,y:b.y,width:SW,height:b.height,class:'pinbg'});mk(sideG,'line',{x1:left,x2:left,y1:b.y,y2:b.y+b.height,class:'edge'});
  for(const l of F.lanes){if(l.y<b.y+TH||l.y>b.y+b.height-BH)continue;
    const on=picked.has(l.id),hov=hovered===l.id&&!on,c=`var(--l-${l.kind})`,sx=b.x+SW-46*px;
    if(on||hov)mk(sideG,'rect',{x:b.x+4*px,y:l.y-16*px,width:SW-8*px,height:32*px,rx:8*px,fill:c,opacity:on?.18:.08,'data-pick':l.id});
    mk(sideG,'text',{x:b.x+12*px,y:l.y+5*px,class:'ln'+(on?' on':''),'font-size':14*px,fill:c,'data-pick':l.id},l.label);
    // The toggle: this lane's annotations, on or off.
    mk(sideG,'rect',{x:sx,y:l.y-9*px,width:34*px,height:18*px,rx:9*px,fill:on?c:'var(--surface-2)',stroke:on?c:'var(--hairline-strong)','stroke-width':px,'data-pick':l.id,class:'tg'});
    mk(sideG,'circle',{cx:on?sx+25*px:sx+9*px,cy:l.y,r:6*px,fill:on?'#fff':'var(--text-muted)','data-pick':l.id,class:'tg'})}
  mk(sideG,'rect',{x:b.x,y:b.y,width:SW,height:TH,class:'pinbg'});};
let queued=0;const later=()=>{if(!queued){queued=1;requestAnimationFrame(()=>{queued=0;frame()})}};
redraw=frame;
// Fit leaves room for the pinned frame: the lanes start under the top scale and the names column.
const tfit=()=>{fit();const r=svg.getBoundingClientRect();if(!r.width)return;
  const px=v.w/r.width,top=66*px+4*px;v={x:v.x-(170*px-(F.x0-24)),y:F.top-top,w:v.w,h:v.h};
  const k=(v.w+170*px)/v.w;v.w*=k;v.h*=k;apply()};
document.getElementById('z-fit').onclick=tfit;addEventListener('resize',tfit);
new MutationObserver(later).observe(svg,{attributes:true,attributeFilter:['viewBox']});
svg.insertBefore(grid,svg.querySelector('g[data-lane]')||null);svg.appendChild(sideG);svg.appendChild(headG);svg.appendChild(footG);
hint();tfit();
</script></body></html>"""


if __name__ == "__main__":
    sys.exit(shared.run(sys.argv[1:], __doc__, SOURCE, "events", read, render))
