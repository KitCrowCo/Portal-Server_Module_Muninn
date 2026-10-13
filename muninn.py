# modules/muninn/muninn.py
"""
Muninn - the UI over the Muninn memory tool (tools/muninn): capture anything, see it by thread, pick a thread back up.
Views: Today (pinned and dated next steps, what the assistant is waiting on you for, what arrived while you were away), Recent (newest captures),
Pads (free scratch text in tabs - the portal's TabManager - saved as you type, kept until its content is dealt with), Pile (closed pads),
Thread (card, next steps, tried, questions, timeline), Search, Import (a Markdown document split at its ## headings into thread pages), Huginn (the assistant: settings, charter, log).
Everything is stored by the tool, per login; this module holds only which view each person had open.
"""
import json, secrets
from fastapi import APIRouter, Request

MODULE_META = {"label": "Muninn", "icon": "&#x1F426;", "description": "Capture anything, find it again, pick a thread back up"}
router = APIRouter()
ENV = {}
UI = BI = IM = MN = HG = TM = None

def init_module(env: dict):
    global UI, BI, IM, MN, HG, TM
    ENV.update(env)
    UI, BI, MN = env["templates"].env.globals.get("UI"), env["tools"]["built_ins"], env["tools"]["muninn"]
    HG = MN.huginn
    IM = env["InterfaceManager"](nesting_level=1, db_path="muninn/im_registry.db")
    TM = BI.TabManager(namespace="muninn_pads", tab_bar_id="mn-pad-tabs", content_id="mn-pad-body", render_content_fn=_pad_render, intent_prefix="muninn_pads", IM=IM, nesting_level=1,
                       empty={"tabs": {"new": {"id": "new", "label": "New pad", "order": 0}}, "active": "new"})   # "new" is a placeholder the render replaces with a real pad, so the tab list is never empty
    IM.scripts.update({f"muninn_{k}": [fn] for k, fn in {"view": _h_view, "capture": _h_capture, "link": _h_link, "next": _h_next, "pin": _h_pin, "card_edit": _h_card_edit, "card_save": _h_card_save, "import": _h_import,
                       "pad_save": _h_pad_save, "pad_set": _h_pad_set, "pad_delete": _h_pad_delete, "pad_note": _h_pad_note, "pad_answer": _h_pad_answer, "suggest": _h_suggest,
                       "huginn_save": _h_huginn_save, "huginn_me": _h_huginn_me, "charter_save": _h_charter_save, "huginn_run": _h_huginn_run, "pads_open_tab": _h_pad_tab_new, "pads_close_tab": _h_pad_tab_close}.items()})

# --- HTML helpers ---

def _post(action: str, **extra) -> str: return f"""hx-post="/im/in" hx-target="body" hx-swap="none" hx-vals='{json.dumps({"type": f"muninn_{action}", "lvl": 1, **extra})}'"""
def _user(request) -> str: return request.state.user.username
def _when(t: str) -> str: return t[5:16].replace("T", " ")
def _chip(s: str) -> str: return f"""<button class="chip" {_post("view", view="thread", slug=s)}>#{UI.escape(s)}</button>"""

def _text_html(text: str, plain: bool = False) -> str: return "".join(f"""<div class="mn-l-{"text" if plain else MN.line_kind(l)}">{UI.escape(l) or "&nbsp;"}</div>""" for l in text.splitlines())

def _capture_form(thread: str = "") -> str:
    hint = f"Add to #{thread} - other #threads, > next, ? question, tried: ..." if thread else "Anything - #thread, > next step, ? question, tried: ... (nothing is required)"
    return f"""<form class="node-form" {_post("capture", thread=thread)}><textarea name="text" class="cm-input" rows="3" placeholder="{UI.escape(hint)}" required></textarea><div class="row"><span class="grow"></span><button type="submit" class="ui-btn">Save</button></div></form>"""

def _entry_html(e: dict) -> str:
    ctx = f"""<span class="status-label" title="{UI.escape(e["ctx"].get("path", ""))}">{UI.escape(e["ctx"]["tab"])}</span>""" if (e.get("ctx") or {}).get("tab") else ""
    link = f"""<details class="mn-link"><summary title="Add to a thread">+#</summary><form {_post("link", entry=e["id"])}><input name="thread" list="mn-thread-list" class="module-select" placeholder="thread name" required></form></details>"""
    return f"""<div class="list-row"><div class="row status-label"><span>{_when(e["t"])}</span>{ctx}{"".join(_chip(s) for s in e["threads"])}{link}</div><div class="pre-wrap">{_text_html(e["text"], e.get("plain", False))}</div></div>"""

def _pin(e: dict, i: int) -> str: return f"""<button class="cm-qbtn" title="{"Unpin from Today" if i in e["pinned"] else "Pin to Today (focus, up to 3)"}" {_post("pin", entry=e["id"], index=i, pin=0 if i in e["pinned"] else 1)}>{"&#x2605;" if i in e["pinned"] else "&#x2606;"}</button>"""

def _next_html(items: list, slug: str = "", empty: str = "No open next steps.") -> str:
    return "".join(f"""<div class="row"><button class="cm-qbtn" title="Done" {_post("next", entry=e["id"], index=i, done=1)}>&#x2713;</button>{_pin(e, i)}<span>{UI.escape(n)}</span>{"" if slug else "".join(_chip(s) for s in e["threads"])}</div>""" for e, i, n in items) or f"""<div class="list-empty">{empty}</div>"""

def _dated_html(items: list, empty: str) -> str:
    d0 = MN.datetime.now().date()
    return "".join(f"""<div class="row"><button class="cm-qbtn" title="Done" {_post("next", entry=e["id"], index=i, done=1)}>&#x2713;</button>{_pin(e, i)}<b>{d.strftime("%a %m-%d")}</b>{' <span class="status-label">(was due - still open)</span>' if d < d0 else ""}<span>{UI.escape(n)}</span>{"".join(_chip(s) for s in e["threads"])}</div>""" for d, e, i, n in items) or f"""<div class="list-empty">{empty}</div>"""

def _section(title: str, body: str, open_: bool = True) -> str: return f"""<details class="sec"{" open" if open_ else ""}><summary>{title}</summary>{body}</details>"""

# --- Views ---

def _today_html(user: str) -> str:
    t = MN.today(user)
    since = f"""<div class="info-bar"><b>Since you were last here:</b> {len(t["since"])} new from the assistant, the agent or shared from another app (below in Recent).</div>""" if t["since"] else ""
    sugg = "".join(f"""<div class="row"><span class="status-label">#{UI.escape(s["thread"])}?</span><span class="grow">{UI.escape(next((e["text"][:140] for e in MN.entries(user) if e["id"] == s["entry"]), ""))}</span><span class="status-label">{UI.escape(s["reason"])}</span><button class="cm-qbtn" title="Add to this thread" {_post("suggest", sid=s["id"], accept=1)}>&#x2713;</button><button class="cm-qbtn" title="No" {_post("suggest", sid=s["id"], accept=0)}>&#x2715;</button></div>""" for s in t["suggestions"][:15])
    props = "".join(f"""<button class="chip" {_post("view", view="pad", slug=m["id"])}>{UI.escape(m["title"])}: {c}</button>""" for m, c in t["proposals"])
    return f"""<div class="row"><span class="form-title">Today</span><span class="status-label">{MN.datetime.now().strftime("%A %m-%d")}</span></div>{since}{_capture_form()}
               {_section("Focus", _next_html(t["focus"], empty="Pin up to three next steps with &#x2606; to keep them here."))}
               {_section("Needs action now", _dated_html(t["now"], "Nothing dated within two days."))}
               {_section("Coming up (14 days)", _dated_html(t["soon"], "Nothing dated in the next two weeks."), bool(t["soon"]))}
               {_section(f"Suggestions from Huginn ({len(t['suggestions'])})", sugg or '<div class="list-empty">None waiting.</div>', bool(sugg))}
               {_section("Pad proposals waiting", f'<div class="row">{props}</div>' if props else '<div class="list-empty">None waiting.</div>', bool(props))}"""

def _recent_html(user: str) -> str:
    return f"""<div class="row"><span class="form-title">Recent</span></div>{_capture_form()}
               {_section("Next steps", _next_html(MN.open_next(user)[:12]))}
               {_section("Captures", "".join(_entry_html(e) for e in MN.entries(user, limit=60)) or '<div class="list-empty">Nothing captured yet.</div>')}"""

def _thread_html(user: str, slug: str, editing: bool = False) -> str:
    p, es = MN.page(user, slug), MN.entries(user, slug)
    if editing: card = f"""<form class="node-form" {_post("card_save", slug=slug)}><input name="title" class="module-select" value="{UI.escape(p["title"])}"><textarea name="body" class="cm-input" rows="16">{UI.escape(p["body"])}</textarea><div class="form-actions"><button type="submit" class="ui-btn">Save</button><button type="button" class="ui-btn" {_post("view", view="thread", slug=slug)}>Cancel</button></div></form>"""
    else: card = f"""<div class="glass" style="padding:.3rem .5rem">{BI.md_plus_transpiler(p["body"]) if p["body"].strip() else '<div class="list-empty">No card yet. Edit to write where this stands: state, decisions, the next small step.</div>'}</div>"""
    tried = "".join(f"""<div class="mn-l-tried">{UI.escape(t)} <span class="status-label">{_when(e["t"])}</span></div>""" for e in es for t in e["tried"])
    qs = "".join(f"""<div class="mn-l-question">{UI.escape(q)} <span class="status-label">{_when(e["t"])}</span></div>""" for e in es for q in e["questions"])
    return f"""<div class="row"><span class="form-title">{UI.escape(p["title"])}</span><span class="status-label">#{UI.escape(slug)} - {len(es)} capture(s)</span>{"" if editing else f'<button class="ui-btn" {_post("card_edit", slug=slug)}>Edit card</button>'}</div>
               {card}
               {_section("Next steps", _next_html(MN.open_next(user, slug), slug))}
               {_section(f"Tried ({tried.count('mn-l-tried')})", tried or '<div class="list-empty">Nothing marked tried: yet.</div>', bool(tried))}
               {_section(f"Questions ({qs.count('mn-l-question')})", qs or '<div class="list-empty">No open questions.</div>', bool(qs))}
               {_capture_form(slug)}
               {_section("Timeline", "".join(_entry_html(e) for e in es) or '<div class="list-empty">No captures on this thread yet.</div>')}"""

def _search_html(user: str, q: str) -> str:
    r = MN.search(user, q)
    pages = "".join(f"""<div class="row">{_chip(t["slug"])}<span>{UI.escape(t["title"])}</span></div>""" for t in r["pages"])
    return f"""<div class="row"><span class="form-title">Search: {UI.escape(q)}</span><span class="status-label">{len(r["pages"])} thread(s), {len(r["entries"])} capture(s)</span></div>
               {_section("Threads", pages or '<div class="list-empty">No thread matches.</div>')}{_section("Captures", "".join(_entry_html(e) for e in r["entries"]) or '<div class="list-empty">No capture matches.</div>')}"""

def _import_html(done: list = None) -> str:
    result = f"""<div class="info-bar">Imported into {len(done)} thread(s): {"".join(_chip(s) for s in done)}</div>""" if done is not None else ""
    return f"""<div class="row"><span class="form-title">Import</span></div>{result}
               <div class="list-empty">Paste a Markdown document. Each <b>## heading</b> becomes a thread (named by the heading) and its section that thread's card - added below the card if the thread already has one. Text before the first heading is saved as a capture.</div>
               <form class="node-form" {_post("import")}><textarea name="text" class="cm-input" rows="18" required></textarea><button type="submit" class="ui-btn">Import</button></form>"""

# --- Pads (tabs through the portal's TabManager: tab id = pad id; open pads are the tabs) ---

async def _pad_render(request, state: dict) -> tuple:
    """TabManager render hook: the tabs follow the open pads (a pad opened from the bridge or the pile appears; a closed one leaves), labels follow pad titles."""
    user = _user(request)
    opened = {m["id"]: m for m in MN.pads(user, "open")} or {(m := MN.pad_new(user))["id"]: m}
    tabs = {k: {**t, "label": opened[k]["title"]} for k, t in state["tabs"].items() if k in opened}
    for k, m in sorted(opened.items(), key=lambda kv: kv[1]["created"]): tabs.setdefault(k, {"id": k, "label": m["title"], "order": max([t.get("order", 0) for t in tabs.values()] + [-1]) + 1})
    state["tabs"] = tabs
    if state.get("active") not in tabs: state["active"] = sorted(tabs.values(), key=lambda t: t.get("order", 0))[-1]["id"]
    return state, _pad_body(user, state["active"])

async def _pads_html(request, focus: str = "") -> str:
    state = await TM._load(request)
    if focus: state["active"] = focus
    state, body = await _pad_render(request, TM.next_active(state))
    await TM._save(request, state)
    return f"""{await TM.tab_bar_fn(state, TM.tab_bar_id, TM.intent_prefix, 1, allow_new=True, closable=True)}<div id="mn-pad-body">{body}</div>"""

async def _h_pad_tab_new(request, payload, imr):
    """The tab bar's + (and the side bar's): a new pad, opened as the active tab. Rendered as the pads view so it works from any view."""
    return await _show(request, imr, {"view": "pad", "slug": MN.pad_new(_user(request))["id"]})

async def _h_pad_tab_close(request, payload, imr):
    """A tab's close: the pad goes to the pile (kept); the render drops its tab."""
    MN.pad_set(_user(request), payload["id"], status="closed")
    return await _show(request, imr, {"view": "pad"})

def _proposal_html(pid: str, r: dict) -> str:
    what = {"move": f"""move to #{UI.escape(r["target"])}""", "delete": "delete", "reduce": f"""reduce{" (original to #" + UI.escape(r["target"]) + ")" if r["target"] else ""}"""}[r["action"]]
    repl = f"""<div class="status-label">becomes:</div><pre class="quote-block">{UI.escape(r["replacement"])}</pre>""" if r["action"] == "reduce" else ""
    if r["status"] != "pending": return f"""<div class="list-row"><span class="status-label">{_when(r["t"])} {UI.escape(r["author"])}: {what} - {UI.escape(r["status"])}</span><pre class="quote-block">{UI.escape(r["block"][:300])}</pre>{f'<div class="status-label">your reply: {UI.escape(r["reply"])}</div>' if r.get("reply") else ""}</div>"""
    return f"""<div class="list-row"><div><b>{what}</b> <span class="status-label">{_when(r["t"])} {UI.escape(r["author"])}{": " + UI.escape(r["reason"]) if r["reason"] else ""}</span></div><pre class="quote-block">{UI.escape(r["block"])}</pre>{repl}
               <form class="row" {_post("pad_answer", slug=pid, prop=r["id"])}><input name="reply" class="module-select" placeholder="Reply (optional): why not, what it missed, what to keep"><button type="submit" name="accept" value="1" class="ui-btn">Accept</button><button type="submit" name="accept" value="0" class="ui-btn">Decline</button></form></div>"""

def _pad_body(user: str, pid: str) -> str:
    p, notes = MN.pad(user, pid), MN.pad_notes(user, pid)
    pending, rest = [r for r in notes if r.get("status") == "pending"], [r for r in notes if r.get("status") != "pending"]
    history = "".join(_proposal_html(pid, r) if r["kind"] == "proposal" else f"""<div class="list-row"><span class="status-label">{_when(r["t"])} {UI.escape(r["author"])}:</span> {UI.escape(r["text"])}</div>""" for r in reversed(rest))
    close = f"""hx-post="/im/in" hx-target="body" hx-swap="none" hx-vals='{json.dumps({"type": "muninn_pads_close_tab", "lvl": 1, "id": pid})}'""" if p["status"] == "open" else _post("pad_set", slug=pid, status="open")
    note_form = f"""<form class="node-form" {_post("pad_note", slug=pid)}><textarea name="text" class="cm-input" rows="2" placeholder="Context for the assistant: what a block is for, what must stay, where things belong" required></textarea><button type="submit" class="ui-btn">Add note</button></form>"""
    return f"""<div class="row"><input name="title" class="module-select grow" value="{UI.escape(p["title"])}" {_post("pad_set", slug=pid)} hx-trigger="change" hx-include="this">
                   <span id="mn-pad-status" class="status-label">saved {_when(p["updated"])}</span>
                   <button class="ui-btn" {close} title="{"Move to the pile - kept until its content is dealt with" if p["status"] == "open" else "Back to the open pads"}">{"Close" if p["status"] == "open" else "Reopen"}</button>
                   <button class="ui-btn" {_post("pad_delete", slug=pid)} hx-confirm="{"Delete this pad, its history and its notes? This cannot be undone." if p["text"].strip() else "Delete this empty pad?"}">Delete</button></div>
               <form id="mn-pad-form" class="node-form" {_post("pad_save", slug=pid)}>
                   <span id="mn-pad-ver"><input type="hidden" name="version" value="{p["version"]}"></span><input type="hidden" name="editor" value="{secrets.token_hex(4)}">
                   <textarea name="text" class="cm-input mn-pad-text" placeholder="Anything. No format, no order - it stays here until it has been moved somewhere or you know it is not needed." {_post("pad_save", slug=pid)} hx-trigger="keyup changed delay:1500ms, blur" hx-include="#mn-pad-form">{UI.escape(p["text"])}</textarea>
                   <button type="submit" class="ui-btn">Save</button></form>
               {_section(f"Proposals ({len(pending)})", "".join(_proposal_html(pid, r) for r in pending) or '<div class="list-empty">None waiting. The assistant will suggest moving, deleting or reducing blocks here; nothing changes until you accept.</div>', bool(pending))}
               {_section("Notes", note_form + history, bool(notes))}"""

def _pile_html(user: str) -> str:
    rows = "".join(f"""<div class="row"><button class="chip" {_post("view", view="pad", slug=m["id"])}>{UI.escape(m["title"])}</button><span class="status-label">{_when(m["updated"])}</span><button class="cm-qbtn" title="Reopen" {_post("pad_set", slug=m["id"], status="open")}>&#x21A9;</button></div>""" for m in MN.pads(user, "closed"))
    return f"""<div class="row"><span class="form-title">Pile</span><span class="status-label">Closed pads. Kept until their content has been moved or is known not to be needed.</span></div>{rows or '<div class="list-empty">The pile is empty.</div>'}"""

# --- Huginn ---

async def _huginn_html(request) -> str:
    user, cfg, admin = _user(request), HG.config(), request.state.user.role == "admin"
    conn = next((c for c in HG.chat_conns() if c["_id"] == cfg["conn_id"]), None)
    models = await MN.ENV["tools"]["ai_manager"].connections.list_models_async(conn) if conn else []
    conns = "".join(f"""<option value="{c["_id"]}"{" selected" if c["_id"] == cfg["conn_id"] else ""}>{UI.escape(c.get("display_name", c["_id"]))}</option>""" for c in HG.chat_conns())
    settings = f"""<form class="node-form" {_post("huginn_save")}>
                       <label class="row"><input type="checkbox" name="enabled" value="1"{" checked" if cfg["enabled"] else ""}> Run passes on a schedule</label>
                       <label class="row"><span class="status-label">Connection</span><select name="conn_id" class="module-select grow"><option value="">(none)</option>{conns}</select></label>
                       <label class="row"><span class="status-label">Model</span><input name="model" class="module-select grow" list="mn-hg-models" value="{UI.escape(cfg["model"])}"><datalist id="mn-hg-models">{"".join(f'<option value="{UI.escape(m)}">' for m in models)}</datalist></label>
                       <label class="row"><span class="status-label">Every (minutes)</span><input name="interval_min" type="number" class="module-select" value="{cfg["interval_min"]}" min="5" step="1"><span class="status-label">Context tokens</span><input name="num_ctx" type="number" class="module-select" value="{cfg["num_ctx"]}" step="1024"></label>
                       <div class="row"><span class="grow"></span><button type="submit" class="ui-btn">Save settings</button></div></form>""" if admin else f"""<div class="status-label">Model: {UI.escape(cfg["model"] or "not set")} - schedule {"on" if cfg["enabled"] else "off"} (set by an admin)</div>"""
    me = user in cfg["users"]
    log = "".join(f"""<div class="list-row status-label">{UI.escape(r["t"][5:16].replace("T", " "))} <b>{UI.escape(r["event"])}</b> {UI.escape(", ".join(f"{k}={v}" for k, v in r.items() if k not in ("t", "event", "raw")))}{f'<pre class="quote-block">{UI.escape(r["raw"])}</pre>' if r.get("raw") else ""}</div>""" for r in HG.recent_log(user))
    return f"""<div class="row"><span class="form-title">Huginn</span><span class="status-label">Proposes only - every change waits for your answer.{" A pass is running now." if HG.running(user) else ""}</span></div>
               <div class="row"><button class="ui-btn" {_post("huginn_me", on=0 if me else 1)}>{"Stop working on my notes" if me else "Work on my notes"}</button><button class="ui-btn" {_post("huginn_run")}>Run a pass now</button></div>
               {_section("Settings", settings, admin and not cfg["model"])}
               {_section("Charter (read at every pass - edit to change what it does)", f'<form class="node-form" {_post("charter_save")}><textarea name="text" class="cm-input" rows="12">{UI.escape(HG.charter(user))}</textarea><div class="row"><span class="grow"></span><button type="submit" class="ui-btn">Save charter</button></div></form>', False)}
               {_section("Log", log or '<div class="list-empty">No passes yet.</div>')}"""

async def _main_html(request, v: dict) -> str:
    user = _user(request)
    if v.get("view") == "pad" and v.get("slug") in {m["id"] for m in MN.pads(user, "closed")}: return _pad_body(user, v["slug"])
    if v.get("view") == "pad": return await _pads_html(request, v.get("slug", ""))
    if v.get("view") == "huginn": return await _huginn_html(request)
    if v.get("view") == "recent": return _recent_html(user)
    if v.get("view") == "pile": return _pile_html(user)
    if v.get("view") == "thread" and v.get("slug"): return _thread_html(user, v["slug"])
    if v.get("view") == "search" and v.get("q"): return _search_html(user, v["q"])
    if v.get("view") == "import": return _import_html()
    return _today_html(user)

def _side_html(user: str, active: str = "") -> str:
    ts, open_pads, piled = MN.threads(user), MN.pads(user, "open"), len(MN.pads(user, "closed"))
    pad_rows = "".join(f"""<div class="side-list-item{" active" if m["id"] == active else ""}" {_post("view", view="pad", slug=m["id"])}><span class="side-list-item-title">{UI.escape(m["title"])}</span><span class="status-label">{_when(m["updated"])}</span></div>""" for m in open_pads)
    rows = "".join(f"""<div class="side-list-item{" active" if t["slug"] == active else ""}" {_post("view", view="thread", slug=t["slug"])}><span class="side-list-item-title">{UI.escape(t["title"])}</span><span class="status-label">{t["count"]}{f' &#xB7; {t["open"]} next' if t["open"] else ""}</span></div>""" for t in ts)
    return f"""<form {_post("view", view="search")}><input name="q" class="module-select" placeholder="Search captures and cards" required></form>
               <div class="row"><button class="ui-btn" {_post("view", view="today")}>Today</button><button class="ui-btn" {_post("view", view="recent")}>Recent</button><button class="ui-btn" {_post("view", view="import")}>Import</button><button class="ui-btn" {_post("view", view="huginn")}>Huginn</button></div>
               <div class="list-panel-hd"><span class="list-panel-title">Pads ({len(open_pads)})</span><button class="btn-icon" title="New pad" {_post("pads_open_tab")}>+</button></div>{pad_rows}
               <div class="row"><button class="ui-btn" {_post("view", view="pile")}>Pile ({piled})</button></div>
               <div class="list-panel-hd"><span class="list-panel-title">Threads ({len(ts)})</span></div>{rows or '<div class="list-empty">Threads appear when a capture has a #tag.</div>'}
               <datalist id="mn-thread-list">{"".join(f'<option value="{t["slug"]}">' for t in ts)}</datalist>"""

async def _view(request) -> dict: return await ENV["get_state"](request, scope="user", namespace="muninn", key="view") or {"view": "today"}

async def _show(request, imr, v: dict, main: str = None):
    """Stores the view, renders it into the main area and refreshes the thread list."""
    HG.ensure_worker()
    await ENV["set_state"](request, v, scope="user", namespace="muninn", key="view")
    imr.oob(main if main is not None else await _main_html(request, v), "mn-main")
    return imr.oob(_side_html(_user(request), v.get("slug", "") if v.get("view") in ("thread", "pad") else ""), "mn-side")

# --- Intent handlers ---

async def _h_view(request, payload, imr): return await _show(request, imr, {k: payload[k] for k in ("view", "slug", "q") if payload.get(k)})

async def _h_capture(request, payload, imr):
    MN.capture(_user(request), payload.get("text", ""), source="muninn", ctx=await MN.context(request), threads=[payload["thread"]] if payload.get("thread") else None)
    return await _show(request, imr, await _view(request))

async def _h_link(request, payload, imr):
    MN.edit(_user(request), payload["entry"], "thread_add", thread=payload["thread"])
    return await _show(request, imr, await _view(request))

async def _h_next(request, payload, imr):
    MN.edit(_user(request), payload["entry"], "next_done" if str(payload.get("done")) == "1" else "next_open", index=int(payload["index"]))
    return await _show(request, imr, await _view(request))

async def _h_pin(request, payload, imr):
    MN.edit(_user(request), payload["entry"], "next_pin" if str(payload.get("pin")) == "1" else "next_unpin", index=int(payload["index"]))
    return await _show(request, imr, await _view(request))

async def _h_suggest(request, payload, imr):
    MN.answer_suggestion(_user(request), payload["sid"], str(payload.get("accept")) == "1")
    return await _show(request, imr, await _view(request))

async def _h_huginn_save(request, payload, imr):
    if request.state.user.role == "admin": HG.save_config(enabled=bool(payload.get("enabled")), conn_id=payload.get("conn_id", ""), model=payload.get("model", "").strip(), interval_min=int(payload.get("interval_min") or 30), num_ctx=int(payload.get("num_ctx") or 16384))
    return await _show(request, imr, {"view": "huginn"})

async def _h_huginn_me(request, payload, imr):
    users = [u for u in HG.config()["users"] if u != _user(request)] + ([_user(request)] if str(payload.get("on")) == "1" else [])
    HG.save_config(users=users)
    return await _show(request, imr, {"view": "huginn"})

async def _h_charter_save(request, payload, imr):
    HG.save_charter(_user(request), payload.get("text", ""))
    return await _show(request, imr, {"view": "huginn"})

async def _h_huginn_run(request, payload, imr):
    HG.run_now(_user(request))
    return await _show(request, imr, {"view": "huginn"})

async def _h_card_edit(request, payload, imr): return await _show(request, imr, {"view": "thread", "slug": payload["slug"]}, _thread_html(_user(request), payload["slug"], editing=True))

async def _h_card_save(request, payload, imr):
    MN.save_page(_user(request), payload["slug"], payload.get("body", ""), title=payload.get("title", ""))
    return await _show(request, imr, {"view": "thread", "slug": payload["slug"]})

async def _h_import(request, payload, imr): return await _show(request, imr, {"view": "import"}, _import_html(MN.import_markdown(_user(request), payload.get("text", ""))))

async def _h_pad_save(request, payload, imr):
    """Saves as you type, without re-rendering the editor. If the pad changed elsewhere, what was typed is already safe in a new pad - the editor moves to that copy so later typing cannot overwrite the other version."""
    r = MN.pad_save(_user(request), payload["slug"], payload.get("text", ""), int(payload.get("version") or 0), editor=payload.get("editor", ""))
    if r["conflict"]:
        await _show(request, imr, {"view": "pad", "slug": r["conflict"]["id"]})
        return imr.oob("This pad changed on another device or by an accepted proposal - your text continues in this copy", "mn-pad-status")
    imr.oob(f"""<input type="hidden" name="version" value="{r["meta"]["version"]}">""", "mn-pad-ver")
    return imr.oob(f"""saved {_when(r["meta"]["updated"])}""", "mn-pad-status")

async def _h_pad_set(request, payload, imr):
    MN.pad_set(_user(request), payload["slug"], title=payload.get("title", ""), status=payload.get("status", ""))
    return await _show(request, imr, {"view": "pad", "slug": payload["slug"]})

async def _h_pad_delete(request, payload, imr):
    MN.pad_delete(_user(request), payload["slug"])
    return await _show(request, imr, {"view": "pad"})

async def _h_pad_note(request, payload, imr):
    MN.pad_note(_user(request), payload["slug"], payload.get("text", ""))
    return await _show(request, imr, {"view": "pad", "slug": payload["slug"]})

async def _h_pad_answer(request, payload, imr):
    status = MN.pad_answer(_user(request), payload["slug"], payload["prop"], str(payload.get("accept")) == "1", payload.get("reply", ""))
    await _show(request, imr, {"view": "pad", "slug": payload["slug"]})
    return imr.oob({"stale": "The block is no longer in the pad exactly as proposed - nothing changed; the proposal is marked stale", "accepted": "Accepted - the pad is updated", "declined": "Declined - your reply is read at the next pass"}.get(status, status), "mn-pad-status")

# --- Route ---

@router.get("/")
async def root(request: Request):
    v, user = await _view(request), _user(request)
    HG.ensure_worker()
    side = UI.toolbar(side="left", content=f'<div id="mn-side" class="scroll-pane">{_side_html(user, v.get("slug", "") if v.get("view") in ("thread", "pad") else "")}</div>', size="15rem", overlay=False, start_open=True, resizable=True, id="mn-left", nesting_level=1)
    return ENV["templates"].TemplateResponse(name="base.html", request=request, context={"request": request, "user": request.state.user, "nesting_level": 1, "shell_id": IM.branch_id, "toolbars": {"left": side}, "content": f'<div id="mn-main" class="scroll-pane">{await _main_html(request, v)}</div>{_PHONE_JS}', "extra_css": CSS + BI.MD_BLOCK_CSS})

_PHONE_JS = """<script>(function() {   /* narrow screens: the thread/pad list is an overlay (see CSS) - start it closed and close it after a choice */
    if (!matchMedia('(max-width: 46rem)').matches) return;
    var bar = document.getElementById('mn-left'), btn = document.getElementById('btn-mn-left'), side = document.getElementById('mn-side');
    if (!bar || !btn) return;
    if (bar.classList.contains('active')) btn.click();
    if (side) side.addEventListener('pointerup', function(e) { if (e.target.closest('.side-list-item, .ui-btn') && bar.classList.contains('active')) setTimeout(function() { btn.click(); }, 150); });
})();</script>"""

CSS = """
.mn-l-next{color:var(--accent);}
.mn-l-question{color:#ffcc00;}
.mn-l-tried{opacity:.75;font-style:italic;}
.mn-link{display:inline-block;}
.mn-link>summary{cursor:pointer;list-style:none;}
.mn-link form{display:inline-block;margin:0 0 0 .2rem;}
textarea.cm-input.mn-pad-text{min-height:55vh;max-height:none;font-family:var(--font-mono);font-variant-ligatures:none;font-feature-settings:"liga" 0,"calt" 0;resize:vertical;}
"""