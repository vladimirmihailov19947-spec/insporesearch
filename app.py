#!/usr/bin/env python3
"""
app.py — Inspo Flask application.
Routes: session/auth, freemium enforcement, cache, history, legacy TG auth.
Worker logic is in worker.py; DB layer in db.py.
"""
import os, uuid, threading, json, secrets, string, random
from flask import Flask, request, jsonify, session, redirect, render_template_string
from dotenv import load_dotenv

load_dotenv(override=True)

import db
import worker
from worker import (
    jobs, tg_run, tg_is_connected,
    _tg_send_code, _tg_sign_in,
    _pending_code_hash,
    SessionPasswordNeededError,
    HAS_TELETHON,
)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or "cr-dev-secret-key"

FREE_LIMIT     = 3
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
FROM_EMAIL     = os.getenv("FROM_EMAIL", "noreply@contentradar.app")
APP_NAME       = "Inspo"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD") or "admin123"

# ── Startup ───────────────────────────────────────────────────────────────────
db.init_db()
db.start_cache_cleanup_thread()

# ── HTML ──────────────────────────────────────────────────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Inspo — Ресёрч для контент-мейкеров</title>
<style>
:root{
  --bg:#080808;--bg2:#0e0e0e;--bg3:#141414;
  --surf:rgba(255,255,255,0.04);--surf2:rgba(255,255,255,0.07);
  --brd:rgba(255,255,255,0.08);--brd2:rgba(255,255,255,0.15);
  --txt:#ffffff;--txt2:rgba(255,255,255,0.55);--txt3:rgba(255,255,255,0.28);
  --accent:#7c5cfc;--accent2:#a78bfa;--pink:#f472b6;
  --green:#22c55e;--blue:#60a5fa;--red:#ef4444;--orange:#fb923c;--yellow:#fbbf24;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Helvetica Now Display","Helvetica Neue",Helvetica,-apple-system,BlinkMacSystemFont,sans-serif;
     background:var(--bg);color:var(--txt);min-height:100vh;-webkit-font-smoothing:antialiased}
.wrap{max-width:980px;margin:0 auto;padding:48px 24px 80px}
h1{font-size:26px;font-weight:700;letter-spacing:-0.5px;
   background:linear-gradient(135deg,var(--accent2),var(--pink));
   -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.sub{color:var(--txt3);font-size:13px;margin:5px 0 10px}

/* runs counter badge */
.runs-badge{display:inline-flex;align-items:center;gap:6px;
  background:var(--surf);border:1px solid var(--brd);border-radius:8px;
  padding:5px 12px;font-size:12px;color:var(--txt3);margin-bottom:24px;cursor:default;
  backdrop-filter:blur(10px)}
.runs-badge b{color:var(--accent2)}
.runs-badge.warn b{color:var(--pink)}

.panel{background:var(--surf);border:1px solid var(--brd);border-radius:16px;padding:22px;
  margin-bottom:12px;backdrop-filter:blur(10px);transition:border-color .2s}
.panel:hover{border-color:var(--brd2)}
.panel-title{font-size:11px;font-weight:700;color:var(--txt3);text-transform:uppercase;
             letter-spacing:1px;margin-bottom:16px;display:flex;align-items:center;gap:8px}
.pill{font-size:10px;padding:2px 8px;border-radius:100px;font-weight:700;letter-spacing:.3px}
.pill-green{background:rgba(34,197,94,.1);color:var(--green);border:1px solid rgba(34,197,94,.2)}
.pill-red{background:rgba(239,68,68,.1);color:var(--red);border:1px solid rgba(239,68,68,.2)}
.pill-blue{background:rgba(96,165,250,.1);color:var(--blue);border:1px solid rgba(96,165,250,.2)}

label{display:block;font-size:10px;font-weight:700;color:var(--txt3);
      text-transform:uppercase;letter-spacing:1px;margin-bottom:7px}
textarea,input[type=text]{width:100%;background:rgba(255,255,255,0.03);
  border:1px solid var(--brd);border-radius:10px;color:var(--txt);
  font-size:14px;padding:12px 15px;resize:vertical;outline:none;
  font-family:inherit;transition:.2s}
textarea{min-height:80px}
textarea:focus,input[type=text]:focus{border-color:rgba(124,92,252,.5);
  background:rgba(255,255,255,0.05)}
textarea.err{border-color:var(--pink);animation:shake .3s}
@keyframes shake{0%,100%{transform:translateX(0)}30%{transform:translateX(-5px)}70%{transform:translateX(5px)}}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}
@media(max-width:620px){.row2{grid-template-columns:1fr}}
/* depth mode switcher */
.depth-switch{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:18px}
.depth-btn{padding:14px 16px;border-radius:12px;border:1px solid var(--brd);
  background:var(--surf);cursor:pointer;transition:.15s;text-align:left;position:relative;
  backdrop-filter:blur(10px)}
.depth-btn:hover{border-color:var(--brd2)}
.depth-btn.on{background:rgba(124,92,252,0.06);border-color:rgba(167,139,250,.35)}
.depth-btn.on.deep{background:rgba(96,165,250,0.06);border-color:rgba(96,165,250,.35)}
.db-icon{font-size:18px;margin-bottom:6px}
.db-title{font-size:13px;font-weight:700;color:var(--txt2);display:flex;align-items:center;gap:6px}
.db-title .db-time{font-size:11px;font-weight:500;color:var(--txt3);margin-left:2px}
.depth-btn.on .db-title{color:var(--txt)}
.db-sub{font-size:11px;color:var(--txt3);margin-top:3px;line-height:1.4}
.depth-btn.on .db-sub{color:var(--txt2)}
.db-badge{position:absolute;top:12px;right:12px;font-size:10px;font-weight:700;
  padding:2px 8px;border-radius:100px;background:rgba(167,139,250,.1);color:var(--accent2);
  border:1px solid rgba(167,139,250,.2)}
.depth-btn.on.deep .db-badge{background:rgba(96,165,250,.1);color:var(--blue);border-color:rgba(96,165,250,.2)}
/* deep results extra blocks */
.deep-block{background:var(--surf);border:1px solid var(--brd);border-radius:14px;
  margin-bottom:14px;overflow:hidden;backdrop-filter:blur(10px)}
.deep-block-head{padding:14px 18px;border-bottom:1px solid var(--brd);
  display:flex;align-items:center;gap:10px}
.deep-block-head h3{font-size:11px;font-weight:700;color:var(--txt3);
  text-transform:uppercase;letter-spacing:1px;flex:1}
.deep-block-body{padding:14px 18px;display:flex;flex-direction:column;gap:8px}
.q-item{background:rgba(255,255,255,0.03);border:1px solid var(--brd);border-radius:8px;
  padding:10px 14px;font-size:13px;color:var(--txt2);line-height:1.5;
  display:flex;align-items:flex-start;gap:10px}
.q-freq{font-size:10px;font-weight:700;color:var(--blue);white-space:nowrap;
  background:rgba(96,165,250,.1);padding:2px 8px;border-radius:100px;margin-top:1px;
  border:1px solid rgba(96,165,250,.2)}
.lang-chip{display:inline-flex;align-items:center;gap:6px;
  background:rgba(255,255,255,0.03);border:1px solid var(--brd);border-radius:8px;
  padding:6px 12px;font-size:13px;color:var(--txt);line-height:1.4;margin:3px}
.lang-chips{display:flex;flex-wrap:wrap;padding:4px 0}
.lang-chip .lc-copy{font-size:10px;color:var(--txt3);cursor:pointer;padding:2px 5px;
  border-radius:4px;background:rgba(255,255,255,0.05);margin-left:4px;transition:.15s}
.lang-chip .lc-copy:hover{color:var(--accent2)}
.ctrl{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:18px}
.seg{display:flex;background:rgba(255,255,255,0.03);border:1px solid var(--brd);
  border-radius:8px;overflow:hidden}
.seg button{padding:7px 13px;border:none;background:transparent;color:var(--txt3);
            cursor:pointer;font-size:13px;font-weight:600;transition:.15s;font-family:inherit}
.seg button.on{background:rgba(124,92,252,.12);color:var(--accent2)}
.seg button:hover:not(.on){color:var(--txt2)}
.seg-lbl{font-size:12px;color:var(--txt3);align-self:center}
.go{margin-left:auto;padding:12px 26px;border-radius:10px;border:none;cursor:pointer;
    font-size:14px;font-weight:700;background:var(--txt);color:var(--bg);
    transition:opacity .2s,transform .2s;font-family:inherit}
.go:hover{opacity:.88;transform:translateY(-1px)}
.go:disabled{opacity:.25;cursor:default;transform:none}

/* Telegram auth */
.tg-auth{display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;margin-bottom:16px}
.tg-auth input{flex:1;min-width:160px;max-width:220px;font-size:14px;padding:10px 14px}
.tg-btn{padding:10px 18px;border-radius:8px;border:none;cursor:pointer;
        font-size:13px;font-weight:700;white-space:nowrap;transition:.2s;font-family:inherit}
.tg-primary{background:var(--txt);color:var(--bg)}.tg-primary:hover{opacity:.88}
.tg-secondary{background:rgba(167,139,250,.08);color:var(--accent2);
  border:1px solid rgba(167,139,250,.2)}
.tg-secondary:hover{background:rgba(167,139,250,.12)}
.tg-msg{font-size:12px;color:var(--txt3);margin-top:6px}
.tg-found{margin-top:14px}
.tg-found-title{font-size:10px;color:var(--txt3);text-transform:uppercase;letter-spacing:1px;
                font-weight:700;margin-bottom:8px}
.ch-list{display:flex;flex-direction:column;gap:5px;max-height:260px;overflow-y:auto}
.ch-item{display:flex;align-items:center;gap:10px;background:rgba(255,255,255,0.02);
         border:1px solid var(--brd);border-radius:8px;padding:8px 12px;cursor:pointer;transition:.15s}
.ch-item:hover{border-color:var(--brd2)}
.ch-item.sel{border-color:rgba(167,139,250,.3);background:rgba(124,92,252,.05)}
.ch-item input[type=checkbox]{accent-color:var(--accent2);width:15px;height:15px;flex-shrink:0}
.ch-name{font-size:13px;font-weight:600;color:var(--txt2)}
.ch-sub{font-size:11px;color:var(--txt3);margin-left:auto}
.ch-src{font-size:10px;padding:2px 7px;border-radius:100px;font-weight:700}
.ch-src-auto{background:rgba(167,139,250,.1);color:var(--accent2);border:1px solid rgba(167,139,250,.2)}
.ch-src-manual{background:rgba(34,197,94,.1);color:var(--green);border:1px solid rgba(34,197,94,.2)}
.ch-manual-row{display:flex;gap:8px;margin-top:10px}
.ch-manual-row input{flex:1;font-size:13px;padding:9px 12px}

/* progress */
.prog{display:none;background:var(--surf);border:1px solid var(--brd);border-radius:14px;
      padding:20px 24px;margin-bottom:16px;backdrop-filter:blur(10px)}
.prog.on{display:block}
.track{background:rgba(255,255,255,0.05);border-radius:100px;height:4px;
  overflow:hidden;margin-bottom:14px}
.bar{height:100%;border-radius:100px;width:0%;
     background:linear-gradient(90deg,var(--accent),var(--pink));transition:width .5s}
.plog{font-size:14px;color:var(--txt2);margin-bottom:4px}
.pstat{font-size:12px;color:var(--txt3)}
.qlist{margin:10px 0 0;display:flex;flex-wrap:wrap;gap:5px}
.qtag{background:rgba(255,255,255,0.04);border:1px solid var(--brd);border-radius:6px;
      padding:3px 9px;font-size:11px;color:var(--txt3)}

/* source bar */
.srcbar{display:none;justify-content:flex-start;gap:8px;flex-wrap:wrap;margin-bottom:18px}
.srcbar.on{display:flex}
.srcbadge{padding:5px 12px;border-radius:8px;font-size:12px;font-weight:600;
          display:flex;align-items:center;gap:6px;backdrop-filter:blur(10px)}
.srcbadge-yt{background:rgba(244,114,182,.08);border:1px solid rgba(244,114,182,.2);color:var(--pink)}
.srcbadge-tg{background:rgba(96,165,250,.08);border:1px solid rgba(96,165,250,.2);color:var(--blue)}
.srcbadge-both{background:rgba(167,139,250,.08);border:1px solid rgba(167,139,250,.2);color:var(--accent2)}

/* sources detail */
.sources-wrap{display:none;margin-bottom:22px}
.sources-wrap.on{display:block}
.sources-title{font-size:10px;font-weight:700;color:var(--txt3);text-transform:uppercase;
               letter-spacing:1px;margin-bottom:10px}
.vstrip{display:flex;gap:8px;overflow-x:auto;padding-bottom:6px;
        scrollbar-width:thin;scrollbar-color:var(--brd) transparent}
.vcard{min-width:220px;max-width:220px;background:var(--surf);border:1px solid var(--brd);
       border-radius:10px;padding:13px;font-size:12px;flex-shrink:0;cursor:pointer;
       transition:.2s;backdrop-filter:blur(10px)}
.vcard:hover{border-color:rgba(167,139,250,.3)}
.vcard.open{border-color:rgba(167,139,250,.5)}
.vcard .vt{font-weight:700;color:var(--txt2);line-height:1.4;margin-bottom:7px;
           display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.vcard .vm{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:5px}
.vbadge{background:rgba(167,139,250,.1);border-radius:5px;padding:2px 7px;
  color:var(--accent2);font-size:11px;border:1px solid rgba(167,139,250,.15)}
.vbadge-tg{color:var(--blue);background:rgba(96,165,250,.1);border-color:rgba(96,165,250,.15)}
.vcard .vch{color:var(--txt3);font-size:11px}
.vdetail{display:none;margin-top:9px;padding-top:9px;border-top:1px solid var(--brd)}
.vdetail.on{display:block}
.vd-label{font-size:10px;font-weight:700;color:var(--txt3);text-transform:uppercase;
          letter-spacing:1px;margin:7px 0 3px}
.vd-text{font-size:11px;color:var(--txt3);line-height:1.5;white-space:pre-wrap;word-break:break-word}
.vtags{display:flex;flex-wrap:wrap;gap:4px}
.vtag{background:rgba(255,255,255,0.04);padding:2px 7px;border-radius:4px;
  font-size:10px;color:var(--txt3);border:1px solid var(--brd)}

/* brief */
.brief-wrap{display:none}
.brief-wrap.on{display:block}
.brief-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.brief-header h2{font-size:19px;font-weight:700;letter-spacing:-.5px}
.brief-meta{font-size:13px;color:var(--txt3);margin-bottom:20px}
.savebtn{padding:8px 16px;border-radius:8px;border:1px solid var(--brd2);
         background:transparent;color:var(--txt2);cursor:pointer;font-size:13px;
         font-weight:600;font-family:inherit;transition:.15s}
.savebtn:hover{border-color:var(--accent2);color:var(--accent2)}

/* cache badge */
.cache-badge{display:inline-flex;align-items:center;gap:6px;
  background:rgba(34,197,94,.08);border:1px solid rgba(34,197,94,.2);border-radius:6px;
  padding:4px 10px;font-size:11px;color:var(--green);margin-left:10px;cursor:default}
.cache-refresh{color:var(--txt3);font-size:10px;cursor:pointer;text-decoration:underline;
  text-underline-offset:2px;margin-left:4px;transition:.15s}
.cache-refresh:hover{color:var(--accent2)}

.topic-card{background:var(--surf);border:1px solid var(--brd);border-radius:14px;
  padding:20px 22px;margin-bottom:8px;position:relative;backdrop-filter:blur(10px);
  transition:border-color .2s}
.topic-card:hover{border-color:var(--brd2)}
.tc-rank{position:absolute;top:18px;right:20px;font-size:18px;font-weight:800;
  color:rgba(255,255,255,.06)}
.tc-top{display:flex;align-items:center;gap:8px;margin-bottom:8px}
.tc-heat{font-size:15px;letter-spacing:1px}
.tc-src{font-size:10px;font-weight:700;padding:2px 8px;border-radius:100px}
.tc-src-yt{background:rgba(244,114,182,.08);color:var(--pink);border:1px solid rgba(244,114,182,.2)}
.tc-src-tg{background:rgba(96,165,250,.08);color:var(--blue);border:1px solid rgba(96,165,250,.2)}
.tc-src-both{background:rgba(167,139,250,.08);color:var(--accent2);border:1px solid rgba(167,139,250,.2)}
.tc-title{font-size:16px;font-weight:700;color:var(--txt);margin-bottom:8px;padding-right:44px;line-height:1.4}
.tc-why{font-size:13px;color:var(--txt2);line-height:1.6;margin-bottom:12px}
/* angles */
.tc-angles{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.tc-angle{display:flex;align-items:flex-start;gap:8px;background:rgba(255,255,255,.03);
  border:1px solid var(--brd);border-radius:8px;padding:8px 12px;font-size:13px;
  color:var(--txt2);line-height:1.4}
.tc-angle-icon{font-size:12px;color:var(--accent2);white-space:nowrap;margin-top:1px;
  background:rgba(167,139,250,.1);padding:2px 6px;border-radius:4px;font-weight:700}
/* hooks */
.hooks-lbl{font-size:10px;font-weight:700;color:var(--pink);text-transform:uppercase;
           letter-spacing:1px;margin-bottom:8px}
.hook{display:flex;align-items:flex-start;gap:10px;margin-bottom:6px;position:relative;padding-right:36px}
.hook-n{min-width:20px;height:20px;border-radius:50%;background:rgba(244,114,182,.1);
        color:var(--pink);font-size:10px;font-weight:700;display:flex;align-items:center;
        justify-content:center;flex-shrink:0;margin-top:2px;border:1px solid rgba(244,114,182,.2)}
.hook-t{font-size:13px;color:var(--txt2);line-height:1.5}
.tc-fmt{margin-top:10px;padding-top:10px;border-top:1px solid var(--brd);
        font-size:12px;color:var(--txt3)}
.tc-fmt b{color:var(--txt2)}
/* quotes toggle */
.tc-quotes-toggle{display:inline-flex;align-items:center;gap:5px;font-size:12px;
  color:var(--txt3);cursor:pointer;padding:4px 10px;border-radius:6px;
  background:rgba(255,255,255,.03);border:1px solid var(--brd);margin-top:2px;
  transition:.15s;user-select:none}
.tc-quotes-toggle:hover{color:var(--txt2);border-color:var(--brd2)}
.tc-quotes-body{display:none;margin-top:10px}
.tc-quotes-body.on{display:block}
.errmsg{background:rgba(239,68,68,.08);border:1px solid rgba(239,68,68,.25);border-radius:10px;
        padding:12px 16px;color:var(--red);font-size:13px;margin-bottom:14px;display:none}
.errmsg.on{display:block}
::-webkit-scrollbar{width:4px;height:4px}
::-webkit-scrollbar-thumb{background:var(--brd2);border-radius:4px}

/* mode + source selector */
.mode-row{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:18px;
  padding-bottom:18px;border-bottom:1px solid var(--brd)}
.mode-seg{display:flex;background:rgba(255,255,255,.03);border:1px solid var(--brd);
  border-radius:8px;overflow:hidden}
.mode-seg button{padding:8px 18px;border:none;background:transparent;color:var(--txt3);
  cursor:pointer;font-size:13px;font-weight:700;transition:.15s;
  letter-spacing:.2px;font-family:inherit}
.mode-seg button.on{background:rgba(124,92,252,.12);color:var(--accent2)}
.mode-seg button:hover:not(.on){color:var(--txt2)}
.src-seg{display:flex;background:rgba(255,255,255,.03);border:1px solid var(--brd);
  border-radius:8px;overflow:hidden}
.src-seg button{padding:7px 13px;border:none;background:transparent;color:var(--txt3);
  cursor:pointer;font-size:13px;font-weight:600;transition:.15s;font-family:inherit}
.src-seg button.on{background:rgba(96,165,250,.1);color:var(--blue)}
.src-seg button:hover:not(.on){color:var(--txt2)}
.content-settings{display:block}
.content-settings.off{display:none}

/* research cards */
.need-card{border-radius:14px;padding:20px 22px;margin-bottom:8px;
  border:1px solid var(--brd);position:relative;overflow:hidden;transition:border-color .2s;
  backdrop-filter:blur(10px)}
.need-card::before{content:'';position:absolute;inset:0;opacity:1;
  pointer-events:none;border-radius:14px}
.heat-hot{background:linear-gradient(135deg,rgba(239,68,68,.07) 0%,rgba(255,255,255,.03) 55%);
  border-color:rgba(248,113,113,.35);border-left:3px solid var(--red)}
.heat-hot::before{background:radial-gradient(ellipse at top left,rgba(239,68,68,.08),transparent 70%)}
.heat-hot:hover{border-color:rgba(248,113,113,.55)}
.heat-warm{background:linear-gradient(135deg,rgba(249,115,22,.06) 0%,rgba(255,255,255,.03) 55%);
  border-color:rgba(251,146,60,.3);border-left:3px solid var(--orange)}
.heat-warm::before{background:radial-gradient(ellipse at top left,rgba(249,115,22,.07),transparent 70%)}
.heat-warm:hover{border-color:rgba(251,146,60,.5)}
.heat-mild{background:linear-gradient(135deg,rgba(217,119,6,.05) 0%,rgba(255,255,255,.03) 55%);
  border-color:rgba(251,191,36,.25);border-left:3px solid var(--yellow)}
.heat-mild::before{background:radial-gradient(ellipse at top left,rgba(217,119,6,.06),transparent 70%)}
.heat-mild:hover{border-color:rgba(251,191,36,.4)}
.heat-cool{background:rgba(255,255,255,.03);border-color:var(--brd);border-left:3px solid rgba(51,65,85,.8)}
.heat-cool:hover{border-color:var(--brd2)}
.heat-label{position:absolute;top:16px;right:18px;font-size:10px;font-weight:700;
  letter-spacing:.5px;text-transform:uppercase;display:flex;align-items:center;gap:4px;
  padding:3px 8px;border-radius:100px}
.heat-label-hot{background:rgba(248,113,113,.1);color:var(--red);border:1px solid rgba(248,113,113,.2)}
.heat-label-warm{background:rgba(251,146,60,.1);color:var(--orange);border:1px solid rgba(251,146,60,.2)}
.heat-label-mild{background:rgba(251,191,36,.1);color:var(--yellow);border:1px solid rgba(251,191,36,.2)}
.heat-label-cool{background:rgba(255,255,255,.05);color:var(--txt3);border:1px solid var(--brd)}
.need-top{display:flex;align-items:flex-start;gap:12px;margin-bottom:10px}
.need-rank{min-width:34px;height:34px;border-radius:8px;background:rgba(255,255,255,.05);
  color:var(--txt3);font-size:14px;font-weight:800;display:flex;align-items:center;
  justify-content:center;flex-shrink:0;border:1px solid var(--brd)}
.need-rank.top3{background:rgba(239,68,68,.1);color:var(--red);border-color:rgba(239,68,68,.2)}
.need-insight{font-size:13px;color:var(--accent2);background:rgba(124,92,252,.08);
  border:1px solid rgba(124,92,252,.2);border-radius:8px;padding:9px 13px;
  margin:10px 0;line-height:1.5;font-style:italic}
.need-badge{font-size:10px;font-weight:700;padding:2px 8px;border-radius:100px;
  white-space:nowrap;align-self:flex-start;margin-top:4px}
.need-badge-pain{background:rgba(239,68,68,.1);color:var(--red);border:1px solid rgba(239,68,68,.2)}
.need-badge-need{background:rgba(34,197,94,.1);color:var(--green);border:1px solid rgba(34,197,94,.2)}
.need-badge-wish{background:rgba(96,165,250,.1);color:var(--blue);border:1px solid rgba(96,165,250,.2)}
.need-info{flex:1}
.need-title{font-size:16px;font-weight:700;color:var(--txt);margin-bottom:4px;padding-right:90px}
.need-count{font-size:12px;font-weight:700;margin-bottom:7px}
.heat-hot .need-count{color:var(--red)}
.heat-warm .need-count{color:var(--orange)}
.heat-mild .need-count{color:var(--yellow)}
.heat-cool .need-count{color:var(--accent2)}
.need-desc{font-size:13px;color:var(--txt2);line-height:1.6;margin-bottom:12px}
.research-meta{background:rgba(96,165,250,.06);border:1px solid rgba(96,165,250,.15);border-radius:10px;
  padding:14px 18px;font-size:13px;color:var(--blue);line-height:1.6;margin-bottom:18px}

/* voice bubbles */
.voice-quotes{display:flex;flex-direction:column;gap:10px;margin-top:4px}
.voice-bubble{display:flex;align-items:flex-start;gap:10px}
.voice-avatar{width:32px;height:32px;border-radius:50%;display:flex;align-items:center;
  justify-content:center;font-size:12px;font-weight:800;flex-shrink:0;margin-top:2px;
  color:#fff;text-transform:uppercase}
.voice-body{flex:1;background:#0e0e18;border-radius:4px 12px 12px 12px;padding:9px 13px}
.voice-text{font-size:13px;color:var(--txt2);line-height:1.55;font-style:italic}
.voice-meta{display:flex;align-items:center;gap:8px;margin-top:5px}
.voice-src{font-size:10px;color:var(--txt3);font-weight:600}
.need-q{display:none}

/* copy button */
.hook-copy{position:absolute;right:0;top:50%;transform:translateY(-50%);
  background:transparent;border:1px solid transparent;border-radius:6px;
  cursor:pointer;color:var(--txt3);padding:4px 7px;font-size:13px;
  transition:.15s;opacity:0;line-height:1}
.hook:hover .hook-copy{opacity:1}
.hook-copy:hover{background:rgba(167,139,250,.1);color:var(--accent2);
  border-color:rgba(167,139,250,.2)}
.hook-copy.copied{color:var(--green)!important;opacity:1!important}

/* counter */
.analyzed-counter{text-align:center;padding:36px 20px;font-size:15px;color:var(--txt3)}
.counter-num{font-size:32px;font-weight:700;color:var(--accent2);display:block;
  margin:8px 0;letter-spacing:-1px}
.counter-label{font-size:13px;color:var(--txt3)}

/* freemium */
.topic-card.locked,.need-card.locked{filter:blur(5px);pointer-events:none;
  user-select:none;opacity:.6;margin-bottom:6px}
.freemium-wall{position:relative;margin-top:-80px;padding-top:80px;
  background:linear-gradient(to bottom,transparent 0%,var(--bg) 35%);
  text-align:center;padding-bottom:8px;z-index:10}
.freemium-box{display:inline-flex;flex-direction:column;align-items:center;
  gap:8px;background:var(--surf);border:1px solid rgba(124,92,252,.3);border-radius:16px;
  padding:24px 32px;max-width:380px;backdrop-filter:blur(20px)}
.freemium-icon{font-size:28px}
.freemium-title{font-size:17px;font-weight:700;color:var(--txt)}
.freemium-sub{font-size:13px;color:var(--txt3)}
.freemium-btn{margin-top:4px;padding:11px 24px;border-radius:10px;border:none;
  cursor:pointer;font-size:14px;font-weight:700;background:var(--txt);
  color:var(--bg);transition:opacity .2s;font-family:inherit}
.freemium-btn:hover{opacity:.88}

/* system prompt */
.sysprompt-toggle{display:flex;align-items:center;gap:8px;cursor:pointer;
  padding:8px 0;user-select:none}
.toggle-lbl{font-size:13px;color:var(--txt3);transition:.15s}
.sysprompt-toggle:hover .toggle-lbl{color:var(--accent2)}
.toggle-arrow{font-size:11px;color:var(--txt3);transition:transform .2s;min-width:12px}
.sysprompt-body{display:none;margin-top:12px}
.sysprompt-body.on{display:block}
.sysprompt-body textarea{min-height:140px;font-size:12px;font-family:monospace;
  color:var(--txt2);line-height:1.55}

/* format selector */
.fmt-wrap{margin-top:18px;padding-top:16px;border-top:1px solid var(--brd)}
.fmt-row{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.fmt-lbl{font-size:10px;font-weight:700;color:var(--txt3);text-transform:uppercase;
  letter-spacing:1px;white-space:nowrap}
.fmt-seg{display:flex;background:rgba(255,255,255,.03);border:1px solid var(--brd);
  border-radius:8px;overflow:hidden}
.fmt-seg button{padding:7px 14px;border:none;background:transparent;color:var(--txt3);
  cursor:pointer;font-size:13px;font-weight:600;transition:.15s;font-family:inherit}
.fmt-seg button.on{background:rgba(124,92,252,.12);color:var(--accent2)}
.fmt-seg button:hover:not(.on){color:var(--txt2)}
.csettings{display:none;gap:14px;flex-wrap:wrap;align-items:flex-end}
.csettings.on{display:flex}
.cs-field{display:flex;flex-direction:column;gap:5px}
.cs-field label{font-size:10px;font-weight:700;color:var(--txt3);text-transform:uppercase;letter-spacing:1px}
.cs-num{width:72px;background:rgba(255,255,255,.03);border:1px solid var(--brd);border-radius:8px;
  color:var(--txt);font-size:14px;padding:8px 10px;outline:none;font-family:inherit;
  -moz-appearance:textfield}
.cs-num::-webkit-inner-spin-button,.cs-num::-webkit-outer-spin-button{-webkit-appearance:none}
.cs-num:focus{border-color:rgba(124,92,252,.5)}

/* carousel cards */
.carousel-section{margin-top:22px}
.carousel-section-title{font-size:13px;font-weight:700;color:var(--accent2);
  margin-bottom:12px;display:flex;align-items:center;gap:8px;
  padding-bottom:10px;border-bottom:1px solid var(--brd)}
.carousel-card{background:var(--surf);border:1px solid var(--brd);border-radius:14px;
  padding:20px 22px;margin-bottom:10px;backdrop-filter:blur(10px);transition:border-color .2s}
.carousel-card:hover{border-color:var(--brd2)}
.cc-header{display:flex;align-items:flex-start;gap:12px;margin-bottom:14px}
.cc-num{min-width:30px;height:30px;border-radius:8px;background:rgba(167,139,250,.1);
  color:var(--accent2);font-size:13px;font-weight:800;display:flex;align-items:center;
  justify-content:center;flex-shrink:0;margin-top:2px;border:1px solid rgba(167,139,250,.2)}
.cc-title{font-size:15px;font-weight:700;color:var(--txt);line-height:1.4}
.cc-goal{font-size:12px;color:var(--txt3);margin-top:4px;line-height:1.5}
.slides-list{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.slide-item{background:rgba(255,255,255,.02);border:1px solid var(--brd);border-radius:9px;
  padding:10px 14px;display:flex;gap:12px;align-items:flex-start}
.slide-n{min-width:22px;height:22px;border-radius:5px;background:rgba(255,255,255,.05);
  color:var(--txt3);font-size:10px;font-weight:700;display:flex;align-items:center;
  justify-content:center;flex-shrink:0;margin-top:1px;border:1px solid var(--brd)}
.slide-content{flex:1}
.slide-title{font-size:12px;font-weight:700;color:var(--txt2);margin-bottom:3px}
.slide-text{font-size:12px;color:var(--txt3);line-height:1.55}
.cc-cta{background:rgba(244,114,182,.06);border:1px solid rgba(244,114,182,.2);border-radius:7px;
  padding:7px 12px;font-size:12px;color:var(--pink);font-style:italic;
  display:flex;align-items:center;gap:6px}

/* ── History section ── */
.hist-section{margin-top:28px}
.hist-section-title{font-size:10px;font-weight:700;color:var(--txt3);text-transform:uppercase;
  letter-spacing:1px;margin-bottom:12px;display:flex;align-items:center;gap:8px}
.hist-section-title span{flex:1}
.hist-count{background:rgba(255,255,255,.06);color:var(--txt3);font-size:10px;font-weight:700;
  padding:2px 7px;border-radius:100px;border:1px solid var(--brd)}
.hist-grid{display:flex;flex-direction:column;gap:6px}
.hist-card{background:var(--surf);border:1px solid var(--brd);border-radius:12px;
  padding:14px 16px;cursor:pointer;transition:.15s;position:relative;backdrop-filter:blur(10px)}
.hist-card:hover{border-color:rgba(167,139,250,.3)}
.hist-card.active{border-color:rgba(167,139,250,.5)}
.hist-card.active::before{content:'';position:absolute;left:0;top:0;bottom:0;
  width:3px;background:linear-gradient(180deg,var(--accent2),var(--pink));
  border-radius:3px 0 0 3px}
.hc-query{font-size:14px;color:var(--txt2);margin-bottom:8px;line-height:1.4;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.hc-meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.hc-badge{font-size:10px;font-weight:700;padding:2px 8px;border-radius:100px;
  background:rgba(255,255,255,.05);color:var(--txt3);border:1px solid var(--brd)}
.hc-badge.yt{color:var(--pink);background:rgba(244,114,182,.08);border-color:rgba(244,114,182,.15)}
.hc-badge.tg{color:var(--blue);background:rgba(96,165,250,.08);border-color:rgba(96,165,250,.15)}
.hc-badge.both{color:var(--accent2);background:rgba(167,139,250,.08);border-color:rgba(167,139,250,.15)}
.hc-badge.cache{color:var(--green);background:rgba(34,197,94,.08);border-color:rgba(34,197,94,.15)}
.hc-date{font-size:11px;color:var(--txt3);margin-left:auto}
.hc-topics{font-size:11px;color:var(--txt3)}
.hist-empty{text-align:center;padding:28px 16px;background:rgba(255,255,255,.02);
  border:1px dashed var(--brd);border-radius:12px;color:var(--txt3);font-size:13px}

/* ── Paywall modal ── */
.modal-overlay{display:none;position:fixed;inset:0;
  background:rgba(0,0,0,.8);backdrop-filter:blur(8px);
  z-index:100;align-items:center;justify-content:center}
.modal-overlay.on{display:flex}
.modal-box{background:rgba(14,14,14,.95);border:1px solid rgba(124,92,252,.25);
  border-radius:20px;padding:32px 36px;max-width:420px;width:90%;text-align:center;
  backdrop-filter:blur(20px)}
.modal-icon{font-size:36px;margin-bottom:12px}
.modal-title{font-size:20px;font-weight:700;color:var(--txt);margin-bottom:8px;letter-spacing:-.5px}
.modal-sub{font-size:14px;color:var(--txt2);line-height:1.6;margin-bottom:24px}
.modal-input{width:100%;background:rgba(255,255,255,.04);border:1px solid var(--brd);
  border-radius:10px;color:var(--txt);font-size:14px;padding:12px 16px;
  outline:none;font-family:inherit;transition:.2s;margin-bottom:10px}
.modal-input:focus{border-color:rgba(124,92,252,.5)}
.modal-btn{width:100%;padding:12px;border-radius:10px;border:none;cursor:pointer;
  font-size:14px;font-weight:700;transition:opacity .2s;margin-bottom:8px;font-family:inherit}
.modal-btn-primary{background:var(--txt);color:var(--bg)}
.modal-btn-primary:hover{opacity:.88}
.modal-btn-secondary{background:rgba(167,139,250,.08);color:var(--accent2);
  border:1px solid rgba(167,139,250,.2)}
.modal-btn-secondary:hover{background:rgba(167,139,250,.12)}
.modal-code-sep{font-size:12px;color:var(--txt3);margin:14px 0 10px;
  display:flex;align-items:center;gap:10px}
.modal-code-sep::before,.modal-code-sep::after{content:'';flex:1;height:1px;background:var(--brd)}
.modal-msg{font-size:12px;color:var(--accent2);margin-top:8px;min-height:18px}
.modal-close{position:absolute;top:16px;right:20px;background:none;border:none;
  color:var(--txt3);font-size:18px;cursor:pointer;padding:4px;transition:.15s}
.modal-close:hover{color:var(--txt)}
.modal-box{position:relative}

/* ── Email prompt banner ── */
.email-prompt{display:none;background:rgba(34,197,94,.06);
  border:1px solid rgba(34,197,94,.2);border-radius:10px;padding:14px 18px;
  margin-bottom:14px;display:flex;align-items:center;gap:14px;flex-wrap:wrap;
  backdrop-filter:blur(10px)}
.email-prompt.on{display:flex}
.ep-text{flex:1;font-size:13px;color:var(--green);min-width:200px}
.ep-form{display:flex;gap:8px;flex:1;min-width:200px}
.ep-form input{flex:1;background:rgba(255,255,255,.04);border:1px solid rgba(34,197,94,.2);
  border-radius:8px;color:var(--txt);font-size:13px;padding:9px 12px;outline:none;font-family:inherit}
.ep-form input:focus{border-color:rgba(34,197,94,.5)}
.ep-btn{padding:9px 16px;border-radius:8px;border:none;cursor:pointer;
  font-size:13px;font-weight:700;background:var(--green);color:#000;
  white-space:nowrap;font-family:inherit}
.ep-close{color:rgba(34,197,94,.3);cursor:pointer;font-size:16px;padding:4px;transition:.15s}
.ep-close:hover{color:var(--green)}
</style>
</head>
<body>
<div class="wrap">
  <h1>Inspo</h1>
  <p class="sub">Анализ YouTube + Telegram → готовые темы для контента</p>

  <!-- Runs counter badge -->
  <div class="runs-badge" id="runsbadge">
    <span>🔬 Ресёрчей использовано: <b id="runsused">0</b> / <b id="runslimit">3</b></span>
  </div>

  <!-- Email prompt (shown after first free run) -->
  <div class="email-prompt" id="emailprompt">
    <div class="ep-text">✉️ Подтвердите email — получите +2 бесплатных ресёрча</div>
    <div class="ep-form">
      <input type="text" id="epemail" placeholder="your@email.com" />
      <button class="ep-btn" onclick="sendEmailCode()">Получить код</button>
    </div>
    <span class="ep-close" onclick="dismissEmailPrompt()">×</span>
  </div>


  <!-- Main query panel -->
  <div class="panel">
    <label>Ваш запрос (в свободной форме)</label>
    <textarea id="q" placeholder="Например: найди горячие темы по ИИ заработок, что людей беспокоит&#10;Или: похудение — боли и страхи аудитории&#10;Или: крипто новичок 2025, видео от 10к просмотров, 20 контроверсивных тем"></textarea>
    <div class="row2">
      <div>
        <label style="margin-top:16px">Ваш формат / ниша (необязательно)</label>
        <input type="text" id="fmt" placeholder="Напр.: бунтарь-разоблачитель, рилсы 30 сек" />
      </div>
      <div>
        <label style="margin-top:16px">Мин. просмотры (YouTube)</label>
        <div class="seg" id="vs">
          <button class="on" data-v="2000">1к+</button>
          <button data-v="5000">5к+</button>
          <button data-v="10000">10к+</button>
          <button data-v="50000">50к+</button>
        </div>
      </div>
    </div>
    <!-- Depth mode -->
    <div class="depth-switch">
      <button class="depth-btn on" id="dbfast" onclick="setDepth('fast')">
        <div class="db-icon">⚡</div>
        <div class="db-title">Быстрый <span class="db-time">~2 мин</span></div>
        <div class="db-sub">Темы для контента · YouTube + TG</div>
        <span class="db-badge">Стандарт</span>
      </button>
      <button class="depth-btn deep" id="dbdeep" onclick="setDepth('deep')">
        <div class="db-icon">🔬</div>
        <div class="db-title">Глубокий <span class="db-time">~7 мин</span></div>
        <div class="db-sub">Темы · вопросы аудитории · язык и фразы</div>
        <span class="db-badge">10× данных</span>
      </button>
    </div>
    <div class="ctrl">
      <span class="seg-lbl" id="topiclbl">Тем:</span>
      <div class="seg" id="cs">
        <button data-c="10">10</button>
        <button class="on" data-c="15">15</button>
        <button data-c="20">20</button>
        <button data-c="30">30</button>
      </div>
      <button class="go" id="gobtn" onclick="go()">Исследовать →</button>
    </div>
  </div>

  <!-- Telegram panel -->
  <div class="panel" id="tgpanel">
    <div class="panel-title">
      <span>📱 Telegram</span>
      <span class="pill pill-red" id="tgstatus">не подключён</span>
    </div>
    <div id="tgauth">
      <div class="tg-auth">
        <div style="flex:1">
          <label>Номер телефона</label>
          <input type="text" id="tgphone" placeholder="+79991234567" />
        </div>
        <button class="tg-btn tg-primary" onclick="sendCode()">Получить код</button>
      </div>
      <div id="tgcodewrap" style="display:none;margin-top:12px">
        <div class="tg-auth">
          <div style="flex:1">
            <label>Код из Telegram</label>
            <input type="text" id="tgcode" placeholder="12345" />
          </div>
          <button class="tg-btn tg-primary" onclick="signIn()">Войти</button>
        </div>
      </div>
      <div id="tg2fawrap" style="display:none;margin-top:12px">
        <div class="tg-auth">
          <div style="flex:1">
            <label>Пароль двухфакторной аутентификации</label>
            <input type="password" id="tg2fa" placeholder="Ваш облачный пароль Telegram" />
          </div>
          <button class="tg-btn tg-primary" onclick="signIn2fa()">Подтвердить</button>
        </div>
      </div>
      <div class="tg-msg" id="tgmsg"></div>
    </div>
    <div id="tgconnected" style="display:none">
      <div id="tgchannels">
        <div class="tg-found-title">Каналы для анализа
          <span style="color:#444;font-weight:400"> — автоматически + ваши</span>
        </div>
        <div class="ch-list" id="chlist"></div>
        <div class="ch-manual-row">
          <input type="text" id="chmanual" placeholder="@channel1, @channel2 — добавить свои каналы" />
          <button class="tg-btn tg-secondary" onclick="addManual()">+ Добавить</button>
        </div>
        <div class="tg-msg" style="margin-top:6px">
          Каналы будут найдены автоматически при запуске исследования
        </div>
      </div>
    </div>
  </div>

  <!-- Settings panel -->
  <div class="panel">
    <div class="mode-row">
      <div class="mode-seg" id="modeseg">
        <button class="on" data-m="content">📝 Контент</button>
        <button data-m="research">🔍 Ресёрч</button>
      </div>
      <div style="display:flex;align-items:center;gap:10px;margin-left:auto;flex-wrap:wrap">
        <span style="font-size:11px;font-weight:700;color:#444;text-transform:uppercase;letter-spacing:.6px">Источник:</span>
        <div class="src-seg" id="srcseg">
          <button class="on" data-s="both">✦ Оба</button>
          <button data-s="youtube">▶ YouTube</button>
          <button data-s="telegram">📱 Telegram</button>
        </div>
      </div>
    </div>
    <div class="content-settings" id="contentsettings">
      <div class="sysprompt-toggle" onclick="toggleSysPrompt()">
        <span class="toggle-arrow" id="sysarrow">▶</span>
        <span class="toggle-lbl">⚙️ Системный промпт (стиль автора)</span>
        <span style="font-size:11px;color:#333;margin-left:auto">влияет на хуки, карусели, тон</span>
      </div>
      <div class="sysprompt-body" id="sysbody">
        <label>Ваш системный промпт</label>
        <textarea id="sysprompt" placeholder="Вставьте системный промпт с описанием вашего стиля, архетипа, запрещённых фраз...&#10;Например: Ты — Бунтарь-Разоблачитель. Пишешь остро, провокационно, против инфоцыган..."></textarea>
      </div>
      <div class="fmt-wrap">
        <div class="fmt-row">
          <span class="fmt-lbl">Контент:</span>
          <div class="fmt-seg" id="fmtseg">
            <button class="on" data-f="reels">📱 Рилсы</button>
            <button data-f="carousels">🎠 Карусели</button>
            <button data-f="both">✦ Всё</button>
          </div>
          <div class="csettings" id="csettings">
            <div class="cs-field">
              <label>Каруселей</label>
              <input type="number" class="cs-num" id="ccount" value="3" min="1" max="10">
            </div>
            <div class="cs-field">
              <label>Слайдов</label>
              <input type="number" class="cs-num" id="cslides" value="5" min="3" max="8">
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div class="errmsg" id="err"></div>

  <div class="prog" id="prog">
    <div class="track"><div class="bar" id="bar"></div></div>
    <div class="plog" id="plog">Запускаю...</div>
    <div class="pstat" id="pstat"></div>
    <div class="qlist" id="qlist"></div>
  </div>

  <div class="srcbar" id="srcbar"></div>
  <div class="sources-wrap" id="srcwrap">
    <div class="sources-title">Источники анализа — нажми для деталей</div>
    <div class="vstrip" id="vstrip"></div>
  </div>

  <div class="brief-wrap" id="bwrap">
    <div class="brief-header">
      <h2>Контент-бриф</h2>
      <button class="savebtn" onclick="save()">Сохранить .txt</button>
    </div>
    <div class="brief-meta" id="bmeta"></div>
    <div id="cards"></div>
  </div>

  <!-- History section -->
  <div class="hist-section" id="histsection">
    <div class="hist-section-title">
      <span>🕐 История исследований</span>
      <span class="hist-count" id="histcount">0</span>
    </div>
    <div class="hist-grid" id="histgrid">
      <div class="hist-empty">Здесь появятся ваши исследования — запустите первый ресёрч</div>
    </div>
  </div>
</div>

<!-- Paywall modal -->
<div class="modal-overlay" id="paywall">
  <div class="modal-box">
    <button class="modal-close" onclick="closePaywall()">×</button>
    <div class="modal-icon">🔒</div>
    <div class="modal-title">Лимит исчерпан</div>
    <div class="modal-sub">Вы использовали все <b>3 бесплатных</b> ресёрча.<br>Введите инвайт-код или встаньте в очередь.</div>
    <div class="modal-code-sep">есть код доступа?</div>
    <input class="modal-input" id="invitecode" placeholder="Введите инвайт-код (напр. BETA2024)" />
    <button class="modal-btn modal-btn-primary" onclick="redeemCode()">Активировать код</button>
    <div class="modal-code-sep">нет кода?</div>
    <input class="modal-input" id="waitlistemail" placeholder="your@email.com" />
    <button class="modal-btn modal-btn-secondary" onclick="joinWaitlist()">📬 Встать в очередь</button>
    <div class="modal-msg" id="paywallmsg"></div>
  </div>
</div>

<!-- Email OTP modal -->
<div class="modal-overlay" id="otpmodal">
  <div class="modal-box">
    <button class="modal-close" onclick="closeOtp()">×</button>
    <div class="modal-icon">✉️</div>
    <div class="modal-title" id="otptitle">Подтверждение email</div>
    <div class="modal-sub" id="otpsub">Введите код из письма</div>
    <input class="modal-input" id="otpcode" placeholder="6-значный код" maxlength="6" />
    <button class="modal-btn modal-btn-primary" onclick="verifyCode()">Подтвердить</button>
    <div class="modal-msg" id="otpmsg"></div>
  </div>
</div>

<script>
const $=id=>document.getElementById(id);
let jobId=null, timer=null, rawTxt='', minV=2000, topicN=15, outputFormat='reels', depthMode='fast';
let appMode='content', sourceFilter='both';
let tgChannels=[];
let crToken=localStorage.getItem('cr_token')||'';
let runsUsed=0, runsLimit=3, userPlan='free';
let pendingEmail='';

// ── Session init ──────────────────────────────────────────────────────────────
async function initSession(){
  if(!crToken){
    try{
      const r=await fetch('/api/session/init',{method:'POST',
        headers:{'Content-Type':'application/json'}}).then(x=>x.json());
      crToken=r.token;
      localStorage.setItem('cr_token',crToken);
    }catch(e){console.warn('session init failed',e);}
  }
  await refreshUser();
  loadHistory();
}

async function refreshUser(){
  if(!crToken)return;
  try{
    const r=await fetch('/api/me',{headers:{'X-CR-Token':crToken}}).then(x=>x.json());
    runsUsed=r.runs_used||0; runsLimit=r.limit||3; userPlan=r.plan||'free';
    updateRunsBadge();
  }catch(e){}
}

function updateRunsBadge(){
  $('runsused').textContent=runsUsed;
  $('runslimit').textContent=runsLimit;
  const badge=$('runsbadge');
  badge.classList.toggle('warn', userPlan==='free' && runsUsed>=runsLimit-1);
}

function apiHeaders(){
  return {'Content-Type':'application/json','X-CR-Token':crToken||''};
}

// ── History ───────────────────────────────────────────────────────────────────
let _activeHistId = null;

function fmtDate(iso){
  if(!iso)return'';
  const d=new Date(iso.replace(' ','T')+'Z');
  const now=new Date();
  const diff=Math.floor((now-d)/86400000);
  if(diff===0)return'сегодня';
  if(diff===1)return'вчера';
  if(diff<7)return diff+'д назад';
  return d.toLocaleDateString('ru',{day:'2-digit',month:'2-digit'});
}

function srcBadge(src){
  if(src==='youtube')return'<span class="hc-badge yt">▶ YouTube</span>';
  if(src==='telegram')return'<span class="hc-badge tg">✈ Telegram</span>';
  return'<span class="hc-badge both">⚡ YouTube+TG</span>';
}

async function loadHistory(){
  if(!crToken)return;
  try{
    const r=await fetch('/api/history',{headers:{'X-CR-Token':crToken}}).then(x=>x.json());
    const runs=r.runs||[];
    $('histcount').textContent=runs.length;
    if(!runs.length){
      $('histgrid').innerHTML='<div class="hist-empty">Здесь появятся ваши исследования — запустите первый ресёрч</div>';
      return;
    }
    $('histgrid').innerHTML=runs.map(run=>`
      <div class="hist-card" id="hc-${run.id}" onclick="loadHistoryItem(${run.id})">
        <div class="hc-query">${esc(run.query_text)}</div>
        <div class="hc-meta">
          ${srcBadge(run.source||'youtube')}
          ${run.mode==='research'?'<span class="hc-badge">🔍 исследование</span>':'<span class="hc-badge">📝 контент</span>'}
          ${run.from_cache?'<span class="hc-badge cache">📦 кэш</span>':''}
          ${run.topic_count?`<span class="hc-topics">${run.topic_count} тем</span>`:''}
          <span class="hc-date">${fmtDate(run.created_at)}</span>
        </div>
      </div>`).join('');
  }catch(e){}
}

async function loadHistoryItem(runId){
  // highlight active
  if(_activeHistId){const prev=document.getElementById('hc-'+_activeHistId);if(prev)prev.classList.remove('active');}
  _activeHistId=runId;
  const card=document.getElementById('hc-'+runId);
  if(card)card.classList.add('active');

  try{
    const r=await fetch(`/api/history/${runId}`,{headers:{'X-CR-Token':crToken}}).then(x=>x.json());
    if(!r.result)return;
    const d=r.result;
    $('bwrap').classList.add('on');
    rawTxt=d.raw_text||'';
    $('bmeta').innerHTML=`<span style="font-size:12px;color:#777">📋 Из истории · ${esc(r.query_text)}</span>`;
    $('cards').innerHTML='';
    if(r.mode==='research'){
      renderResearch(d.needs||[],d.research_meta||'');
    } else {
      renderCards(d.topics||[],d.output_format||'reels');
      renderCarousels(d.carousels||[]);
    }
    if(d.depth==='deep'&&(d.questions?.length||d.lang_phrases?.length)){
      renderDeepInsights(d.questions||[],d.lang_phrases||[]);
    }
    $('bwrap').scrollIntoView({behavior:'smooth'});
  }catch(e){console.warn(e);}
}

// ── Depth mode ────────────────────────────────────────────────────────────────
function setDepth(d){
  depthMode=d;
  $('dbfast').classList.toggle('on', d==='fast');
  $('dbdeep').classList.toggle('on', d==='deep');
  if(d==='deep'){
    document.querySelectorAll('#cs button').forEach(b=>{
      const v=+b.dataset.c;
      b.disabled=(v>10);
      if(v>10){b.classList.remove('on');}
    });
    const cur=document.querySelector('#cs button.on');
    if(!cur||+cur.dataset.c>10){
      document.querySelectorAll('#cs button').forEach(b=>b.classList.remove('on'));
      document.querySelector('#cs button[data-c="10"]').classList.add('on');
      topicN=10;
    }
    $('gobtn').textContent='Глубокое исследование →';
  } else {
    document.querySelectorAll('#cs button').forEach(b=>{b.disabled=false;});
    $('gobtn').textContent='Исследовать →';
  }
  localStorage.setItem('yr_depth',d);
}

// ── Seg controls ──────────────────────────────────────────────────────────────
$('vs').addEventListener('click',e=>{
  if(!e.target.dataset.v)return;
  document.querySelectorAll('#vs button').forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on'); minV=+e.target.dataset.v;
});
$('cs').addEventListener('click',e=>{
  if(!e.target.dataset.c||e.target.disabled)return;
  document.querySelectorAll('#cs button').forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on'); topicN=+e.target.dataset.c;
});
$('modeseg').addEventListener('click',e=>{
  if(!e.target.dataset.m)return;
  document.querySelectorAll('#modeseg button').forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on');
  appMode=e.target.dataset.m;
  $('contentsettings').classList.toggle('off',appMode==='research');
  localStorage.setItem('yr_mode',appMode);
});
$('srcseg').addEventListener('click',e=>{
  if(!e.target.dataset.s)return;
  document.querySelectorAll('#srcseg button').forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on');
  sourceFilter=e.target.dataset.s;
  localStorage.setItem('yr_source',sourceFilter);
});
$('fmtseg').addEventListener('click',e=>{
  if(!e.target.dataset.f)return;
  document.querySelectorAll('#fmtseg button').forEach(b=>b.classList.remove('on'));
  e.target.classList.add('on');
  outputFormat=e.target.dataset.f;
  $('csettings').classList.toggle('on',outputFormat!=='reels');
  localStorage.setItem('yr_format',outputFormat);
});

(function initSaved(){
  const m=localStorage.getItem('yr_mode');
  if(m&&m!=='content'){
    document.querySelectorAll('#modeseg button').forEach(b=>b.classList.toggle('on',b.dataset.m===m));
    appMode=m; $('contentsettings').classList.add('off');
  }
  const s=localStorage.getItem('yr_source');
  if(s){
    document.querySelectorAll('#srcseg button').forEach(b=>b.classList.toggle('on',b.dataset.s===s));
    sourceFilter=s;
  }
  const f=localStorage.getItem('yr_format');
  if(f&&f!=='reels'){
    document.querySelectorAll('#fmtseg button').forEach(b=>b.classList.toggle('on',b.dataset.f===f));
    outputFormat=f; $('csettings').classList.add('on');
  }
  const v=localStorage.getItem('yr_sysprompt');
  if(v) $('sysprompt').value=v;
  if(localStorage.getItem('yr_sysprompt_open')==='1'){
    $('sysbody').classList.add('on'); $('sysarrow').textContent='▼';
  }
  const dv=localStorage.getItem('yr_depth');
  if(dv==='deep') setDepth('deep');
})();

function toggleSysPrompt(){
  const open=$('sysbody').classList.toggle('on');
  $('sysarrow').textContent=open?'▼':'▶';
  localStorage.setItem('yr_sysprompt_open',open?'1':'0');
}
$('sysprompt').addEventListener('input',()=>localStorage.setItem('yr_sysprompt',$('sysprompt').value));

// ── Telegram auth ─────────────────────────────────────────────────────────────
async function checkTgStatus(){
  const r=await fetch('/tg/status').then(x=>x.json());
  if(r.connected){
    $('tgstatus').textContent='подключён'; $('tgstatus').className='pill pill-green';
    $('tgauth').style.display='none'; $('tgconnected').style.display='block';
  }
}
checkTgStatus();

async function sendCode(){
  const phone=$('tgphone').value.trim();
  if(!phone){$('tgmsg').textContent='Введите номер';return;}
  $('tgmsg').textContent='Отправляю код...';
  const r=await fetch('/tg/send_code',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({phone})}).then(x=>x.json());
  if(r.ok){$('tgcodewrap').style.display='block';$('tgmsg').textContent='Код отправлен в Telegram';}
  else{$('tgmsg').textContent='Ошибка: '+r.error;}
}

async function signIn(){
  const phone=$('tgphone').value.trim(),code=$('tgcode').value.trim();
  $('tgmsg').textContent='Вхожу...';
  const r=await fetch('/tg/sign_in',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({phone,code})}).then(x=>x.json());
  if(r.ok) checkTgStatus();
  else if(r.need_password){$('tg2fawrap').style.display='block';$('tgmsg').textContent='Введите пароль двухфакторной аутентификации';}
  else{$('tgmsg').textContent='Ошибка: '+r.error;}
}

async function signIn2fa(){
  const phone=$('tgphone').value.trim(),code=$('tgcode').value.trim(),password=$('tg2fa').value.trim();
  if(!password){$('tgmsg').textContent='Введите пароль';return;}
  $('tgmsg').textContent='Проверяю пароль...';
  const r=await fetch('/tg/sign_in',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({phone,code,password})}).then(x=>x.json());
  if(r.ok){$('tg2fawrap').style.display='none';checkTgStatus();}
  else{$('tgmsg').textContent='Ошибка: '+r.error;}
}

function addManual(){
  const val=$('chmanual').value.trim(); if(!val)return;
  val.split(/[,\s]+/).forEach(u=>{
    u=u.replace(/^@/,'').trim();
    if(u&&!tgChannels.find(c=>c.username===u))
      tgChannels.push({username:u,title:'@'+u,subs:null,source:'manual',selected:true});
  });
  $('chmanual').value=''; renderChannels();
}

function renderChannels(){
  $('chlist').innerHTML=tgChannels.map((c,i)=>`
    <div class="ch-item ${c.selected?'sel':''}" onclick="toggleCh(${i})">
      <input type="checkbox" ${c.selected?'checked':''} onclick="event.stopPropagation();toggleCh(${i})">
      <span class="ch-name">${esc(c.title||'@'+c.username)}</span>
      ${c.subs?`<span class="ch-sub">${fmtNum(c.subs)} подп.</span>`:''}
      <span class="ch-src ch-src-${c.source==='manual'?'manual':'auto'}">${c.source==='manual'?'ручной':'авто'}</span>
    </div>`).join('');
}
function toggleCh(i){tgChannels[i].selected=!tgChannels[i].selected;renderChannels();}
function fmtNum(n){
  if(!n)return'';if(n>=1000000)return(n/1000000).toFixed(1)+'M';
  if(n>=1000)return(n/1000).toFixed(0)+'K';return n;
}

// ── Email prompt & OTP ────────────────────────────────────────────────────────
function showEmailPrompt(){
  if(localStorage.getItem('ep_dismissed')==='1')return;
  $('emailprompt').classList.add('on');
}
function dismissEmailPrompt(){
  $('emailprompt').classList.remove('on');
  localStorage.setItem('ep_dismissed','1');
}

async function sendEmailCode(){
  const email=$('epemail').value.trim();
  if(!email){$('epemail').style.borderColor='#f472b6';return;}
  pendingEmail=email;
  try{
    const r=await fetch('/api/auth/request_code',{method:'POST',
      headers:apiHeaders(),body:JSON.stringify({email})}).then(x=>x.json());
    if(r.ok){
      $('emailprompt').classList.remove('on');
      $('otptitle').textContent='Проверьте почту';
      $('otpsub').textContent='Код отправлен на '+email;
      $('otpmodal').classList.add('on');
    } else {
      alert('Ошибка: '+(r.error||'Попробуйте снова'));
    }
  }catch(e){alert('Ошибка сети');}
}

async function verifyCode(){
  const code=$('otpcode').value.trim();
  if(!code||code.length!==6){$('otpmsg').textContent='Введите 6 цифр';return;}
  try{
    const r=await fetch('/api/auth/verify_code',{method:'POST',
      headers:apiHeaders(),body:JSON.stringify({email:pendingEmail,code})}).then(x=>x.json());
    if(r.ok){
      $('otpmodal').classList.remove('on');
      $('otpmsg').textContent='';
      await refreshUser();
      localStorage.setItem('ep_dismissed','1');
    } else {
      $('otpmsg').textContent=r.error||'Неверный код';
    }
  }catch(e){$('otpmsg').textContent='Ошибка сети';}
}
function closeOtp(){$('otpmodal').classList.remove('on');}

// ── Paywall ───────────────────────────────────────────────────────────────────
function showPaywall(){$('paywall').classList.add('on');}
function closePaywall(){$('paywall').classList.remove('on');}

async function redeemCode(){
  const code=$('invitecode').value.trim().toUpperCase();
  if(!code){$('paywallmsg').textContent='Введите код';return;}
  try{
    const r=await fetch('/api/auth/redeem_code',{method:'POST',
      headers:apiHeaders(),body:JSON.stringify({code})}).then(x=>x.json());
    if(r.ok){
      $('paywallmsg').textContent='✅ Код активирован! Обновляем...';
      await refreshUser();
      setTimeout(()=>closePaywall(),1200);
    } else {
      $('paywallmsg').textContent=r.error||'Неверный или использованный код';
    }
  }catch(e){$('paywallmsg').textContent='Ошибка сети';}
}

async function joinWaitlist(){
  const email=$('waitlistemail').value.trim();
  if(!email){$('paywallmsg').textContent='Введите email';return;}
  try{
    await fetch('/api/waitlist',{method:'POST',
      headers:apiHeaders(),body:JSON.stringify({email})});
    $('paywallmsg').textContent='✅ Вы в очереди! Напишем когда откроем доступ.';
    $('waitlistemail').disabled=true;
  }catch(e){$('paywallmsg').textContent='Ошибка';}
}

// ── Main flow ─────────────────────────────────────────────────────────────────
function showErr(m){$('err').textContent=m;$('err').classList.add('on');}
function hideErr(){$('err').classList.remove('on');}
function setProg(p,m,s){$('bar').style.width=p+'%';$('plog').textContent=m;$('pstat').textContent=s||'';}

function go(){
  const q=$('q').value.trim();
  if(!q){$('q').classList.add('err');setTimeout(()=>$('q').classList.remove('err'),1500);return;}
  hideErr();
  $('bwrap').classList.remove('on');
  $('srcwrap').classList.remove('on');
  $('srcbar').classList.remove('on');
  $('vstrip').innerHTML=''; $('qlist').innerHTML='';
  $('gobtn').disabled=true;
  $('prog').classList.add('on');
  setProg(3,'Анализирую запрос...');

  const manualRaw=$('chmanual').value.trim();
  if(manualRaw) addManual();
  const selectedTg=tgChannels.filter(c=>c.selected).map(c=>c.username);

  fetch('/start',{method:'POST',headers:apiHeaders(),
    body:JSON.stringify({query:q,format:$('fmt').value.trim(),
      min_views:minV,topic_count:topicN,tg_channels:selectedTg,
      system_prompt:$('sysprompt').value.trim(),
      output_format:outputFormat,
      carousel_count:parseInt($('ccount').value)||3,
      carousel_slides:parseInt($('cslides').value)||5,
      mode:appMode,source_filter:sourceFilter,depth:depthMode})})
  .then(r=>{
    if(r.status===402) return r.json().then(d=>{showPaywall();done();throw null;});
    if(!r.ok) return r.json().then(d=>{showErr(d.error||'Ошибка');done();throw null;});
    return r.json();
  })
  .then(d=>{
    if(!d)return;
    jobId=d.job_id;
    timer=setInterval(poll,1400);
  })
  .catch(e=>{if(e)showErr('Ошибка: '+e.message);done();});
}

function poll(){
  if(!jobId)return;
  fetch('/status/'+jobId,{headers:{'X-CR-Token':crToken}}).then(r=>r.json()).then(d=>{
    setProg(d.pct,d.msg,d.stat||'');
    if(d.queries) $('qlist').innerHTML=d.queries.map(q=>`<span class="qtag">🔍 ${esc(q)}</span>`).join('');
    if(d.tg_channels&&d.tg_channels.length){
      d.tg_channels.forEach(ch=>{
        if(!tgChannels.find(c=>c.username===ch.username))
          tgChannels.push({...ch,source:'auto',selected:true});
      });
      renderChannels();
    }
    if(d.sources) renderSources(d.sources);
    if(d.status==='done'){
      clearInterval(timer);
      rawTxt=d.raw_text||'';
      const stats=d.stats||{};
      const tgUsed=stats.tg_comments>0;
      $('prog').classList.remove('on');
      $('bwrap').classList.add('on');
      $('bmeta').innerHTML=
        `${d.meta||''}`+
        (d.from_cache?`<span class="cache-badge">📦 Из кэша (${fmtDate(d.cached_at||'')})<span class="cache-refresh" onclick="goForce()">обновить</span></span>`:'')
        +`<br><br>`+
        `<span style="display:inline-flex;gap:8px;flex-wrap:wrap">`+
        `<span style="background:#1a1118;border:1px solid #f472b644;color:#f472b6;padding:4px 10px;border-radius:6px;font-size:12px">`+
        `▶ YouTube — ${stats.yt_videos||0} видео · ${stats.yt_comments||0} записей</span>`+
        (tgUsed
          ?`<span style="background:#111a1f;border:1px solid #60a5fa44;color:#60a5fa;padding:4px 10px;border-radius:6px;font-size:12px">`+
            `📱 Telegram — ${stats.tg_channels||0} каналов · ${stats.tg_comments||0} записей</span>`
          :`<span style="background:#1a1a1a;border:1px solid #444;color:#555;padding:4px 10px;border-radius:6px;font-size:12px">`+
            `📱 Telegram — не использовался</span>`)+
        `</span>`;
      animateCounter(stats,()=>{
        if(d.mode==='research'){renderResearch(d.needs||[],d.research_meta||'');}
        else{renderCards(d.topics||[],d.output_format||'reels');renderCarousels(d.carousels||[]);}
        if(d.depth==='deep'&&(d.questions?.length||d.lang_phrases?.length)){
          renderDeepInsights(d.questions||[],d.lang_phrases||[]);
        }
        renderSrcBar(stats);
        done();
        $('bwrap').scrollIntoView({behavior:'smooth'});
        refreshUser().then(()=>{
          // show email prompt after first run if anon
          if(runsUsed===1 && userPlan==='free') showEmailPrompt();
        });
        loadHistory();
      });
    }
    if(d.status==='error'){
      clearInterval(timer); showErr(d.msg||'Ошибка');
      $('prog').classList.remove('on'); done();
    }
  }).catch(()=>{});
}

function goForce(){
  // Re-run skipping cache — set a flag in query
  const q=$('q');
  q.value=q.value.trim()+'  ';  // tiny whitespace change breaks hash
  go();
}

function renderSources(sources){
  $('srcwrap').classList.add('on');
  $('vstrip').innerHTML=sources.map((v,i)=>`
    <div class="vcard" onclick="toggleDetail(${i})" id="vc${i}">
      <div class="vt">${esc(v.title)}</div>
      <div class="vm">
        ${v.source==='youtube'
          ?`<span class="vbadge">👁 ${fmtNum(v.views)}</span><span class="vbadge">💬 ${v.comments}</span>`
          :`<span class="vbadge vbadge-tg">📱 TG</span><span class="vbadge vbadge-tg">📝 ${v.posts} постов</span>`}
        ${v.has_transcript?'<span class="vbadge" style="color:#4ade80;background:#0d1f14">субтитры</span>':''}
      </div>
      <div class="vch">${esc(v.channel)}</div>
      <div class="vdetail" id="vd${i}">
        ${v.description?`<div class="vd-label">Описание</div><div class="vd-text">${esc(v.description.slice(0,400))}</div>`:''}
        ${v.tags&&v.tags.length?`<div class="vd-label">SEO теги</div><div class="vtags">${v.tags.slice(0,20).map(t=>`<span class="vtag">${esc(t)}</span>`).join('')}</div>`:''}
        ${v.transcript?`<div class="vd-label">Субтитры</div><div class="vd-text">${esc(v.transcript.slice(0,400))}…</div>`:''}
        ${v.sample_posts?`<div class="vd-label">Примеры постов</div><div class="vd-text">${esc(v.sample_posts)}</div>`:''}
      </div>
    </div>`).join('');
}
function toggleDetail(i){$('vc'+i).classList.toggle('open');$('vd'+i).classList.toggle('on');}

function renderSrcBar(stats){
  if(!stats.yt_comments&&!stats.tg_comments)return;
  $('srcbar').classList.add('on');
  $('srcbar').innerHTML=
    (stats.yt_comments?`<div class="srcbadge srcbadge-yt">▶ YouTube — ${stats.yt_videos} видео · ${stats.yt_comments} записей</div>`:'')+
    (stats.tg_comments?`<div class="srcbadge srcbadge-tg">📱 Telegram — ${stats.tg_channels} каналов · ${stats.tg_comments} записей</div>`:'')+
    (stats.yt_comments&&stats.tg_comments?`<div class="srcbadge srcbadge-both">🟣 Пересечения — приоритет в брифе</div>`:'');
}

function flames(n){return Array.from({length:Math.min(n||1,3)},()=>'🔥').join('');}
function srcClass(s){if(s==='youtube')return'tc-src-yt';if(s==='telegram')return'tc-src-tg';return'tc-src-both';}
function srcLabel(s){if(s==='youtube')return'▶ YouTube';if(s==='telegram')return'📱 Telegram';return'🟣 Оба источника';}

const AVATAR_COLORS=['#7c3aed','#db2777','#0891b2','#059669','#d97706','#dc2626','#7c3aed'];
function avatarColor(str){let h=0;for(let i=0;i<str.length;i++)h=(h*31+str.charCodeAt(i))&0xfffffff;return AVATAR_COLORS[h%AVATAR_COLORS.length];}
function avatarLetter(str){return(str||'?').trim()[0].toUpperCase();}

function voiceBubbles(quotes,src){
  if(!quotes||!quotes.length)return'';
  const sl=src==='youtube'?'YouTube':'Telegram';
  return`<div class="voice-quotes">`+quotes.map(q=>{
    const col=avatarColor(q),ltr=avatarLetter(q);
    return`<div class="voice-bubble"><div class="voice-avatar" style="background:${col}">${ltr}</div>
      <div class="voice-body"><div class="voice-text">«${esc(q)}»</div>
      <div class="voice-meta"><span class="voice-src">${sl}</span></div></div></div>`;
  }).join('')+`</div>`;
}

function copyHook(btn,text){
  navigator.clipboard.writeText(text).then(()=>{
    btn.textContent='✓';btn.classList.add('copied');
    setTimeout(()=>{btn.textContent='⎘';btn.classList.remove('copied');},1600);
  }).catch(()=>{});
}

function animateCounter(stats,onDone){
  const total=(stats.yt_comments||0)+(stats.tg_comments||0);
  const videos=stats.yt_videos||0,channels=stats.tg_channels||0;
  $('cards').innerHTML=`<div class="analyzed-counter" id="acounter">
    <span class="counter-num" id="cnum">0</span>
    <span class="counter-label">комментариев проанализировано</span>
    <span class="counter-label" style="margin-top:4px;display:block;color:#333">
      ${videos?`▶ ${videos} видео`:''}${channels?` · 📱 ${channels} каналов`:''}
    </span></div>`;
  let cur=0;const step=Math.max(1,Math.ceil(total/35));
  const t=setInterval(()=>{
    cur=Math.min(cur+step,total);
    const el=$('cnum');if(el)el.textContent=cur.toLocaleString('ru');
    if(cur>=total){clearInterval(t);setTimeout(onDone,600);}
  },28);
}

const FREE_LIMIT_UI=5;
function applyFreemiumWall(total){
  if(userPlan!=='free')return;  // paid/beta/admin — видят всё
  if(total<=FREE_LIMIT_UI)return;
  const locked=total-FREE_LIMIT_UI;
  const word=locked===1?'тема':locked<5?'темы':'тем';
  $('cards').querySelectorAll('.topic-card,.need-card').forEach((c,i)=>{
    if(i>=FREE_LIMIT_UI)c.classList.add('locked');
  });
  const wall=document.createElement('div');
  wall.className='freemium-wall';
  wall.innerHTML=`<div class="freemium-box">
    <div class="freemium-icon">🔒</div>
    <div class="freemium-title">Ещё ${locked} ${word} скрыто</div>
    <div class="freemium-sub">Полный анализ доступен в Pro</div>
    <button class="freemium-btn" onclick="showPaywall()">Разблокировать все темы →</button>
  </div>`;
  $('cards').appendChild(wall);
}

function angleIcon(a){
  const s=a.toLowerCase();
  if(s.includes('яппинг')||s.includes('мнение')||s.includes('opinion'))return'🎙 яппинг';
  if(s.includes('инструкц')||s.includes('how to')||s.includes('шаг'))return'📋 инструкция';
  if(s.includes('разбор')||s.includes('анализ'))return'🔍 разбор';
  if(s.includes('истор')||s.includes('кейс'))return'📖 история';
  if(s.includes('список')||s.includes('топ'))return'📊 список';
  if(s.includes('vs')||s.includes('против')||s.includes('сравн'))return'⚔️ сравнение';
  return'💡 формат';
}

function renderCards(topics,fmt){
  const showHooks=fmt!=='carousels';
  $('cards').innerHTML=topics.map((t,i)=>`
    <div class="topic-card">
      <div class="tc-rank">#${i+1}</div>
      <div class="tc-top">
        <span class="tc-heat">${flames(t.heat)}</span>
        <span class="tc-src ${srcClass(t.source||'both')}">${srcLabel(t.source||'both')}</span>
      </div>
      <div class="tc-title">${esc(t.title)}</div>
      <div class="tc-why">${esc(t.why)}</div>

      ${showHooks&&t.hooks&&t.hooks.length?`
        <div class="hooks-lbl">Хуки</div>
        ${t.hooks.map((h,j)=>`
          <div class="hook">
            <div class="hook-n">${j+1}</div>
            <div class="hook-t">${esc(h)}</div>
            <button class="hook-copy" onclick="copyHook(this,'${esc(h).replace(/'/g,"\\'")}')">⎘</button>
          </div>`).join('')}`:''}

      ${t.quotes&&t.quotes.length?`
        <span class="tc-quotes-toggle" onclick="toggleQuotes(this)">
          💬 ${t.quotes.length} цитат${t.quotes.length===1?'а':'ы'} из комментов ▾
        </span>
        <div class="tc-quotes-body">${voiceBubbles(t.quotes,t.source||'both')}</div>`:''}

      ${t.format&&showHooks?`<div class="tc-fmt"><b>Формат:</b> ${esc(t.format)}</div>`:''}
    </div>`).join('');
  applyFreemiumWall(topics.length);
}

function toggleQuotes(el){
  const body=el.nextElementSibling;
  const open=body.classList.toggle('on');
  el.innerHTML=el.innerHTML.replace(open?'▾':'▴', open?'▴':'▾');
}

function needBadge(type){
  if(type==='боль') return'<span class="need-badge need-badge-pain">😤 Боль</span>';
  if(type==='желание') return'<span class="need-badge need-badge-wish">✨ Желание</span>';
  return'<span class="need-badge need-badge-need">🎯 Потребность</span>';
}
function heatClass(i){if(i<3)return'heat-hot';if(i<7)return'heat-warm';if(i<12)return'heat-mild';return'heat-cool';}
function heatLabel(i){
  if(i<3)return'<div class="heat-label heat-label-hot">🔥 Горящая</div>';
  if(i<7)return'<div class="heat-label heat-label-warm">⚡ Горячая</div>';
  if(i<12)return'<div class="heat-label heat-label-mild">🌡 Тёплая</div>';
  return'<div class="heat-label heat-label-cool">📊 Нишевая</div>';
}

function renderResearch(needs,meta){
  $('cards').innerHTML='';
  if(meta)$('cards').innerHTML=`<div class="research-meta">${esc(meta)}</div>`;
  needs.forEach((n,i)=>{
    const div=document.createElement('div');
    div.className=`need-card ${heatClass(i)}`;
    div.innerHTML=`${heatLabel(i)}
      <div class="need-top">
        <div class="need-rank ${i<3?'top3':''}">#${i+1}</div>
        <div class="need-info">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap">
            <div class="need-title">${esc(n.title)}</div>${needBadge(n.type)}
          </div>
          ${n.count?`<div class="need-count">${esc(n.count)}</div>`:''}
          <div class="need-desc">${esc(n.desc)}</div>

          ${n.insight?`<div class="need-insight">💡 ${esc(n.insight)}</div>`:''}

          ${n.quotes&&n.quotes.length?`
            <span class="tc-quotes-toggle" onclick="toggleQuotes(this)">
              💬 ${n.quotes.length} цитат${n.quotes.length===1?'а':'ы'} ▾
            </span>
            <div class="tc-quotes-body">${voiceBubbles(n.quotes,'both')}</div>`:''}
        </div>
      </div>`;
    $('cards').appendChild(div);
  });
  applyFreemiumWall(needs.length);
}

function renderCarousels(carousels){
  if(!carousels||!carousels.length)return;
  const sec=document.createElement('div');
  sec.className='carousel-section';
  sec.innerHTML=`<div class="carousel-section-title">🎠 Карусели (${carousels.length})</div>`+
    carousels.map((c,i)=>`
    <div class="carousel-card">
      <div class="cc-header"><div class="cc-num">${i+1}</div>
        <div><div class="cc-title">${esc(c.title)}</div>
          ${c.goal?`<div class="cc-goal">${esc(c.goal)}</div>`:''}</div>
      </div>
      <div class="slides-list">
        ${(c.slides||[]).map((s,j)=>`
          <div class="slide-item"><div class="slide-n">${j+1}</div>
            <div class="slide-content">
              <div class="slide-title">${esc(s.title)}</div>
              <div class="slide-text">${esc(s.text)}</div>
            </div></div>`).join('')}
      </div>
      ${c.cta?`<div class="cc-cta">👉 ${esc(c.cta)}</div>`:''}</div>`).join('');
  $('cards').appendChild(sec);
}

function done(){$('gobtn').disabled=false;}
function save(){
  if(!rawTxt)return;
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([rawTxt],{type:'text/plain;charset=utf-8'}));
  a.download='brief_'+$('q').value.slice(0,35).replace(/\s+/g,'_')+'.txt';
  a.click();
}
function renderDeepInsights(questions, phrases){
  // Questions block
  if(questions.length){
    const qb=document.createElement('div');
    qb.className='deep-block';
    qb.innerHTML=`<div class="deep-block-head">
      <span style="font-size:18px">❓</span>
      <h3>Вопросы аудитории <span style="color:#60a5fa;font-size:11px;font-weight:500">${questions.length} вопросов из комментов</span></h3>
    </div>
    <div class="deep-block-body">${
      questions.map(q=>`<div class="q-item">
        <span class="q-freq">${q.count||''}×</span>
        <span>${esc(q.text||q)}</span>
      </div>`).join('')
    }</div>`;
    $('cards').appendChild(qb);
  }
  // Language phrases block
  if(phrases.length){
    const lb=document.createElement('div');
    lb.className='deep-block';
    lb.innerHTML=`<div class="deep-block-head">
      <span style="font-size:18px">🗣</span>
      <h3>Язык аудитории <span style="color:#a78bfa;font-size:11px;font-weight:500">фразы для заголовков и хуков</span></h3>
    </div>
    <div class="deep-block-body">
      <div class="lang-chips">${
        phrases.map(p=>`<div class="lang-chip">
          ${esc(p.text||p)}
          <span class="lc-copy" onclick="copyPhrase(this,'${(p.text||p).replace(/'/g,"\\'")}')">копировать</span>
        </div>`).join('')
      }</div>
    </div>`;
    $('cards').appendChild(lb);
  }
}
function copyPhrase(el,text){
  navigator.clipboard.writeText(text).then(()=>{
    el.textContent='✓'; el.style.color='#4ade80';
    setTimeout(()=>{el.textContent='копировать';el.style.color='';},1500);
  });
}

function esc(s){return(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
$('q').addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))go();});

// ── Init ──────────────────────────────────────────────────────────────────────
initSession();
</script>
</body>
</html>
"""

# ── Auth helpers ──────────────────────────────────────────────────────────────
def _send_otp_email(email: str, code: str) -> bool:
    """Send OTP via Resend. Returns True on success."""
    if not RESEND_API_KEY:
        # Dev mode: just print the code
        print(f"[DEV] OTP for {email}: {code}")
        return True
    try:
        import resend as _resend
        _resend.api_key = RESEND_API_KEY
        _resend.Emails.send({
            "from": FROM_EMAIL,
            "to": email,
            "subject": f"{APP_NAME}: ваш код подтверждения",
            "text": (
                f"Ваш код для {APP_NAME}: {code}\n\n"
                "Действителен 15 минут.\n\n"
                "Если вы не запрашивали код — просто проигнорируйте это письмо."
            ),
        })
        return True
    except Exception as e:
        print(f"[email] Failed to send OTP to {email}: {e}")
        return False

def _get_user_from_request():
    token = request.headers.get("X-CR-Token", "").strip()
    return db.get_user_by_token(token) if token else None

# ── Routes ────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    """Landing page."""
    import os
    landing_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "landing.html")
    try:
        with open(landing_path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        # Fallback to app if landing not found
        return HTML

@app.route("/app")
def app_page():
    """Main research tool."""
    from flask import make_response
    resp = make_response(HTML)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    return resp

# ── Session API ───────────────────────────────────────────────────────────────
@app.route("/api/session/init", methods=["POST"])
def session_init():
    user = db.create_anon_user()
    return jsonify(token=user["token"], plan=user["plan"], runs_used=user["runs_used"])

@app.route("/api/me")
def me():
    user = _get_user_from_request()
    if not user:
        return jsonify(error="no session"), 401
    db.touch_user(user["id"])
    limit = 999 if user["plan"] != "free" else FREE_LIMIT
    return jsonify(runs_used=user["runs_used"], limit=limit, plan=user["plan"],
                   email=user.get("email"))

# ── Auth API ──────────────────────────────────────────────────────────────────
@app.route("/api/auth/request_code", methods=["POST"])
def request_code():
    user = _get_user_from_request()
    if not user:
        return jsonify(ok=False, error="Нет сессии"), 401
    email = (request.json or {}).get("email", "").strip().lower()
    if not email or "@" not in email:
        return jsonify(ok=False, error="Некорректный email"), 400
    code = db.create_auth_code(email)
    ok = _send_otp_email(email, code)
    return jsonify(ok=ok)

@app.route("/api/auth/verify_code", methods=["POST"])
def verify_code():
    user = _get_user_from_request()
    if not user:
        return jsonify(ok=False, error="Нет сессии"), 401
    b = request.json or {}
    email = b.get("email", "").strip().lower()
    code  = b.get("code", "").strip()
    if not db.verify_auth_code(email, code):
        return jsonify(ok=False, error="Неверный или просроченный код")
    linked = db.link_email(user["token"], email)
    if not linked:
        return jsonify(ok=False, error="Этот email уже используется другим аккаунтом")
    return jsonify(ok=True)

@app.route("/api/auth/redeem_code", methods=["POST"])
def redeem_code():
    user = _get_user_from_request()
    if not user:
        return jsonify(ok=False, error="Нет сессии"), 401
    code = (request.json or {}).get("code", "").strip().upper()
    if not code:
        return jsonify(ok=False, error="Введите код")
    plan = db.redeem_invite_code(code, user["id"])
    if not plan:
        return jsonify(ok=False, error="Неверный или уже использованный код")
    db.upgrade_plan(user["id"], plan)
    return jsonify(ok=True, plan=plan)

@app.route("/api/waitlist", methods=["POST"])
def waitlist():
    """Just store email for waitlist (no-op DB insert beyond existing users)."""
    email = (request.json or {}).get("email", "").strip().lower()
    if email and "@" in email:
        # Best-effort: create or ignore user with this email
        try:
            with db._conn() as c:
                c.execute("INSERT OR IGNORE INTO users (token, email) VALUES (?,?)",
                          (str(uuid.uuid4()), email))
        except Exception:
            pass
    return jsonify(ok=True)

# ── History API ───────────────────────────────────────────────────────────────
@app.route("/api/history")
def history():
    user = _get_user_from_request()
    if not user:
        return jsonify(runs=[])
    rows = db.get_history(user["id"], limit=20)
    return jsonify(runs=rows)

@app.route("/api/history/<int:run_id>")
def history_item(run_id):
    user = _get_user_from_request()
    if not user:
        return jsonify(error="no session"), 401
    item = db.get_history_item(run_id, user["id"])
    if not item:
        return jsonify(error="not found"), 404
    return jsonify(item)

# ── Legacy TG routes ──────────────────────────────────────────────────────────
@app.route("/tg/status")
def tg_status():
    return jsonify(connected=tg_is_connected())

@app.route("/tg/send_code", methods=["POST"])
def tg_send_code():
    phone = (request.json or {}).get("phone", "").strip()
    if not phone:
        return jsonify(ok=False, error="Нет номера")
    try:
        hash_ = tg_run(_tg_send_code(phone))
        _pending_code_hash[phone] = hash_
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e))

@app.route("/tg/sign_in", methods=["POST"])
def tg_sign_in():
    b = request.json or {}
    phone    = b.get("phone", "").strip()
    code     = b.get("code", "").strip()
    password = b.get("password", "").strip()
    hash_    = _pending_code_hash.get(phone)
    if not hash_:
        return jsonify(ok=False, error="Сначала запросите код")
    try:
        tg_run(_tg_sign_in(phone, code, hash_, password or None))
        return jsonify(ok=True)
    except SessionPasswordNeededError:
        return jsonify(ok=False, need_password=True,
                       error="Требуется пароль двухфакторной аутентификации")
    except Exception as e:
        return jsonify(ok=False, error=str(e))

# ── Main research route ───────────────────────────────────────────────────────
@app.route("/start", methods=["POST"])
def start():
    b = request.json or {}
    q = b.get("query", "").strip()
    if not q:
        return jsonify(error="Пустой запрос"), 400

    # ── Session & freemium check ──
    user = _get_user_from_request()
    if not user:
        # Create anon user on-the-fly (legacy clients without token)
        user = db.create_anon_user()
    db.touch_user(user["id"])

    if user["plan"] == "free" and user["runs_used"] >= FREE_LIMIT:
        return jsonify(error="limit_reached", runs_used=user["runs_used"],
                       limit=FREE_LIMIT), 402

    # ── Cache check ──
    mode          = b.get("mode", "content")
    source_filter = b.get("source_filter", "both")
    output_format = b.get("output_format", "reels")
    depth         = b.get("depth", "fast")  # "fast" | "deep"
    cache_key     = db.make_cache_key(q, mode, source_filter + ("_deep" if depth == "deep" else ""))
    cached        = db.get_cache(cache_key)

    if cached:
        fake_jid = str(uuid.uuid4())
        result   = json.loads(cached["result_json"])
        result.update(status="done", pct=100, msg="Готово (из кэша)!",
                      from_cache=True, cached_at=cached["created_at"],
                      output_format=output_format)
        jobs[fake_jid] = result
        db.increment_cache_hits(cache_key)
        db.increment_runs(user["id"])
        db.save_history(user["id"], q, mode, source_filter, result, from_cache=True)
        # auto-cleanup fake job after 30 min
        def _del():
            import time; time.sleep(1800)
            jobs.pop(fake_jid, None)
        threading.Thread(target=_del, daemon=True).start()
        return jsonify(job_id=fake_jid)

    # ── Spawn real job ──
    jid = str(uuid.uuid4())
    jobs[jid] = dict(status="running", pct=0, msg="Запускаю...", stat="",
                     queries=[], sources=[], tg_channels=[],
                     topics=[], carousels=[], meta="", raw_text="",
                     output_format=output_format, from_cache=False, depth=depth)

    user_id = user["id"]

    def on_done(job_id, result_dict):
        """Called by worker when job finishes successfully."""
        db.increment_runs(user_id)
        db.save_cache(cache_key, q, mode, result_dict)
        db.save_history(user_id, q, mode, source_filter, result_dict, from_cache=False)

    threading.Thread(target=worker.run_job, daemon=True, kwargs=dict(
        job_id=jid, user_query=q,
        user_format=b.get("format", "").strip(),
        min_views=int(b.get("min_views", 2000)),
        topic_count=min(int(b.get("topic_count", 10)), 10 if depth == "deep" else 20),
        tg_channels_input=b.get("tg_channels", []),
        system_prompt=b.get("system_prompt", "").strip(),
        output_format=output_format,
        carousel_count=int(b.get("carousel_count", 3)),
        carousel_slides=int(b.get("carousel_slides", 5)),
        mode=mode,
        source_filter=source_filter,
        depth=depth,
        user_id=user_id,
        cache_key=cache_key,
        on_done=on_done,
    )).start()

    return jsonify(job_id=jid)

@app.route("/status/<jid>")
def status(jid):
    j = jobs.get(jid)
    if not j:
        return jsonify(status="error", msg="Не найдено"), 404
    return jsonify(j)

# ── Admin panel ───────────────────────────────────────────────────────────────
ADMIN_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Inspo · Admin</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{background:#08080f;color:#ccc;font-family:-apple-system,sans-serif;min-height:100vh}
.topbar{background:#0d0d18;border-bottom:1px solid #1a1a2e;padding:14px 28px;
  display:flex;align-items:center;gap:16px}
.topbar h1{font-size:16px;font-weight:800;background:linear-gradient(90deg,#a78bfa,#f472b6);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.topbar span{font-size:12px;color:#444;margin-left:auto}
.topbar a{font-size:12px;color:#666;text-decoration:none}
.topbar a:hover{color:#a78bfa}
.wrap{max-width:1100px;margin:0 auto;padding:28px 20px;display:grid;gap:24px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.stat{background:#0e0e16;border:1px solid #1e1e2a;border-radius:12px;padding:18px 20px}
.stat-val{font-size:32px;font-weight:800;color:#fff;margin-bottom:4px}
.stat-lbl{font-size:12px;color:#555;text-transform:uppercase;letter-spacing:.5px}
.card{background:#0e0e16;border:1px solid #1e1e2a;border-radius:12px;overflow:hidden}
.card-head{padding:14px 20px;border-bottom:1px solid #1a1a2e;display:flex;align-items:center;gap:10px}
.card-head h2{font-size:13px;font-weight:700;color:#888;text-transform:uppercase;letter-spacing:.5px;flex:1}
table{width:100%;border-collapse:collapse;font-size:13px}
th{padding:10px 16px;text-align:left;font-size:11px;color:#444;font-weight:700;
  text-transform:uppercase;letter-spacing:.5px;border-bottom:1px solid #1a1a2e}
td{padding:10px 16px;border-bottom:1px solid #111;color:#bbb}
tr:last-child td{border-bottom:none}
tr:hover td{background:#111118}
.badge{display:inline-block;padding:2px 8px;border-radius:20px;font-size:11px;font-weight:700}
.badge.paid{background:#0f1a10;color:#4ade80}
.badge.free{background:#1a1010;color:#f87171}
.badge.used{background:#1a1010;color:#f87171}
.badge.avail{background:#0f1a10;color:#4ade80}
.badge.beta{background:#160e20;color:#c084fc}
.gen-form{display:flex;gap:10px;padding:14px 20px;align-items:center}
.gen-input{background:#13131a;border:1px solid #1e1e2a;border-radius:8px;
  padding:8px 12px;color:#eee;font-size:13px;width:180px;outline:none}
.gen-input:focus{border-color:#a78bfa}
.gen-btn{background:linear-gradient(135deg,#a78bfa,#f472b6);border:none;
  border-radius:8px;padding:8px 16px;color:#fff;font-size:13px;font-weight:700;
  cursor:pointer;white-space:nowrap}
.gen-btn:hover{opacity:.85}
.gen-btn.sec{background:#1e1e2a;color:#888}
.gen-btn.sec:hover{background:#252535;color:#ccc}
.code-out{padding:0 20px 14px;display:none}
.code-list{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.code-chip{background:#13131a;border:1px solid #a78bfa44;border-radius:6px;
  padding:4px 12px;font-size:13px;font-family:monospace;color:#a78bfa;
  cursor:pointer;user-select:all}
.code-chip:hover{border-color:#a78bfa;background:#1a1028}
.del-btn{background:none;border:none;color:#333;cursor:pointer;font-size:13px;padding:0 4px}
.del-btn:hover{color:#f87171}
.msg{font-size:12px;color:#4ade80;margin-top:6px}
.login-wrap{min-height:100vh;display:flex;align-items:center;justify-content:center}
.login-box{background:#0e0e16;border:1px solid #1e1e2a;border-radius:16px;
  padding:36px 32px;width:320px;text-align:center}
.login-box h2{font-size:20px;font-weight:800;margin-bottom:6px;
  background:linear-gradient(90deg,#a78bfa,#f472b6);
  -webkit-background-clip:text;-webkit-text-fill-color:transparent}
.login-box p{font-size:13px;color:#444;margin-bottom:24px}
.login-inp{width:100%;background:#13131a;border:1px solid #1e1e2a;border-radius:8px;
  padding:11px 14px;color:#eee;font-size:14px;outline:none;margin-bottom:12px}
.login-inp:focus{border-color:#a78bfa}
.login-btn{width:100%;background:linear-gradient(135deg,#a78bfa,#f472b6);
  border:none;border-radius:8px;padding:11px;color:#fff;font-size:15px;
  font-weight:700;cursor:pointer}
.err{color:#f87171;font-size:13px;margin-top:8px}
.search-inp{background:#13131a;border:1px solid #1e1e2a;border-radius:8px;
  padding:7px 12px;color:#eee;font-size:13px;width:220px;outline:none}
.search-inp:focus{border-color:#a78bfa}
</style>
</head>
<body>
{% if not logged_in %}
<div class="login-wrap">
  <div class="login-box">
    <h2>Inspo</h2>
    <p>Панель администратора</p>
    <form method="post" action="/admin/login">
      <input class="login-inp" type="password" name="password" placeholder="Пароль" autofocus>
      <button class="login-btn" type="submit">Войти</button>
      {% if error %}<div class="err">{{ error }}</div>{% endif %}
    </form>
  </div>
</div>
{% else %}
<div class="topbar">
  <h1>⚡ Inspo Admin</h1>
  <span>Всего пользователей: {{ stats.total_users }}</span>
  <a href="/admin/logout">Выйти</a>
</div>
<div class="wrap">

  <!-- Stats -->
  <div class="stats">
    <div class="stat"><div class="stat-val">{{ stats.total_users }}</div><div class="stat-lbl">Пользователей</div></div>
    <div class="stat"><div class="stat-val">{{ stats.paid_users }}</div><div class="stat-lbl">Paid</div></div>
    <div class="stat"><div class="stat-val">{{ stats.total_runs }}</div><div class="stat-lbl">Всего ресёрчей</div></div>
    <div class="stat"><div class="stat-val">{{ stats.runs_today }}</div><div class="stat-lbl">Сегодня</div></div>
    <div class="stat"><div class="stat-val">{{ stats.cache_hits }}</div><div class="stat-lbl">Из кэша</div></div>
    <div class="stat"><div class="stat-val">{{ stats.free_codes }}</div><div class="stat-lbl">Свободных кодов</div></div>
  </div>

  <!-- Invite codes -->
  <div class="card">
    <div class="card-head">
      <h2>🎟 Инвайт-коды</h2>
    </div>
    <div class="gen-form">
      <input class="gen-input" id="customcode" placeholder="Свой код (напр. FRIEND01)" maxlength="20">
      <button class="gen-btn" onclick="addCode()">+ Добавить</button>
      <input class="gen-input" id="gencount" type="number" value="5" min="1" max="50" style="width:80px">
      <button class="gen-btn sec" onclick="genCodes()">🎲 Генерировать</button>
    </div>
    <div class="code-out" id="newcodes">
      <div style="font-size:12px;color:#555">Новые коды (нажми чтобы скопировать):</div>
      <div class="code-list" id="codelist"></div>
      <div class="msg" id="codemsg"></div>
    </div>
    <table>
      <tr><th>Код</th><th>План</th><th>Статус</th><th>Использован</th></tr>
      {% for c in codes %}
      <tr>
        <td style="font-family:monospace;color:#a78bfa">{{ c.code }}</td>
        <td><span class="badge {{ c.plan }}">{{ c.plan }}</span></td>
        <td>{% if c.used_by %}<span class="badge used">использован</span>{% else %}<span class="badge avail">свободен</span>{% endif %}</td>
        <td style="color:#555">{{ c.used_at or '—' }}</td>
      </tr>
      {% endfor %}
    </table>
  </div>

  <!-- Users -->
  <div class="card">
    <div class="card-head">
      <h2>👥 Пользователи</h2>
      <input class="search-inp" id="usersearch" placeholder="Поиск по email..." oninput="filterUsers()">
    </div>
    <table id="userstable">
      <tr><th>#</th><th>Email</th><th>План</th><th>Ресёрчей</th><th>Последний визит</th><th></th></tr>
      {% for u in users %}
      <tr class="user-row">
        <td style="color:#444">{{ u.id }}</td>
        <td>{{ u.email or '<span style="color:#333">анонимный</span>' }}</td>
        <td><span class="badge {{ u.plan }}" id="plan-{{ u.id }}">{{ u.plan }}</span></td>
        <td style="color:{% if u.runs_used >= 3 and u.plan == 'free' %}#f87171{% else %}#ccc{% endif %}">
          {{ u.runs_used }}{% if u.plan == 'free' %}/3{% endif %}
        </td>
        <td style="color:#555">{{ u.last_seen or '—' }}</td>
        <td>
          {% if u.plan == 'free' %}
          <button class="gen-btn" style="padding:4px 10px;font-size:11px" onclick="upgradePlan({{ u.id }})">↑ paid</button>
          {% else %}
          <button class="gen-btn sec" style="padding:4px 10px;font-size:11px" onclick="downgradePlan({{ u.id }})">↓ free</button>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
    </table>
  </div>

  <!-- Recent searches -->
  <div class="card">
    <div class="card-head"><h2>🔍 Последние ресёрчи</h2></div>
    <table>
      <tr><th>Запрос</th><th>Режим</th><th>Источник</th><th>Кэш</th><th>Время</th></tr>
      {% for r in recent %}
      <tr>
        <td style="max-width:400px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ r.query_text }}</td>
        <td><span class="badge free">{{ r.mode }}</span></td>
        <td style="color:#888">{{ r.source }}</td>
        <td>{% if r.from_cache %}<span style="color:#4ade80">📦 кэш</span>{% else %}—{% endif %}</td>
        <td style="color:#555">{{ r.created_at }}</td>
      </tr>
      {% endfor %}
    </table>
  </div>

</div>

<script>
function filterUsers(){
  const q=document.getElementById('usersearch').value.toLowerCase();
  document.querySelectorAll('.user-row').forEach(r=>{
    r.style.display=r.textContent.toLowerCase().includes(q)?'':'none';
  });
}

async function addCode(){
  const code=document.getElementById('customcode').value.trim().toUpperCase();
  if(!code){alert('Введи код');return;}
  const r=await fetch('/admin/api/codes',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({codes:[code],plan:'paid'})}).then(x=>x.json());
  if(r.added){
    showCodes(r.codes);
    document.getElementById('customcode').value='';
  } else { alert(r.error||'Ошибка'); }
}

async function genCodes(){
  const n=parseInt(document.getElementById('gencount').value)||5;
  const r=await fetch('/admin/api/codes',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({generate:n,plan:'paid'})}).then(x=>x.json());
  if(r.added) showCodes(r.codes);
}

function showCodes(codes){
  document.getElementById('newcodes').style.display='block';
  document.getElementById('codelist').innerHTML=codes.map(c=>
    `<div class="code-chip" onclick="copyCode(this,'${c}')">${c}</div>`).join('');
}

function copyCode(el,code){
  navigator.clipboard.writeText(code).then(()=>{
    el.style.background='#1a2a1a';
    el.style.borderColor='#4ade80';
    el.style.color='#4ade80';
    setTimeout(()=>{el.style='';},1500);
  });
}

async function upgradePlan(uid){
  const r=await fetch('/admin/api/users/'+uid+'/plan',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({plan:'paid'})}).then(x=>x.json());
  if(r.ok) location.reload();
}
async function downgradePlan(uid){
  if(!confirm('Понизить до free?'))return;
  const r=await fetch('/admin/api/users/'+uid+'/plan',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({plan:'free'})}).then(x=>x.json());
  if(r.ok) location.reload();
}
</script>
{% endif %}
</body>
</html>"""

def _admin_stats():
    import sqlite3
    conn = sqlite3.connect(db.DB_PATH)
    conn.row_factory = sqlite3.Row
    s = {}
    s["total_users"]  = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    s["paid_users"]   = conn.execute("SELECT COUNT(*) FROM users WHERE plan!='free'").fetchone()[0]
    s["total_runs"]   = conn.execute("SELECT COUNT(*) FROM research_history").fetchone()[0]
    s["runs_today"]   = conn.execute("SELECT COUNT(*) FROM research_history WHERE date(created_at)=date('now')").fetchone()[0]
    s["cache_hits"]   = conn.execute("SELECT COALESCE(SUM(hit_count),0) FROM research_cache").fetchone()[0]
    s["free_codes"]   = conn.execute("SELECT COUNT(*) FROM invite_codes WHERE used_by IS NULL").fetchone()[0]
    conn.close()
    return s

def _admin_data():
    import sqlite3
    conn = sqlite3.connect(db.DB_PATH)
    conn.row_factory = sqlite3.Row
    codes  = [dict(r) for r in conn.execute("SELECT * FROM invite_codes ORDER BY used_by IS NULL DESC, code").fetchall()]
    users  = [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY id DESC LIMIT 50").fetchall()]
    recent = [dict(r) for r in conn.execute(
        "SELECT query_text,mode,source,from_cache,created_at FROM research_history ORDER BY id DESC LIMIT 30"
    ).fetchall()]
    conn.close()
    return codes, users, recent

@app.route("/admin", methods=["GET"])
def admin():
    if not session.get("admin"):
        return render_template_string(ADMIN_HTML, logged_in=False, error=None)
    codes, users, recent = _admin_data()
    return render_template_string(ADMIN_HTML, logged_in=True,
        stats=_admin_stats(), codes=codes, users=users, recent=recent)

@app.route("/admin/login", methods=["POST"])
def admin_login():
    pwd = request.form.get("password", "")
    if pwd == ADMIN_PASSWORD:
        session["admin"] = True
        return redirect("/admin")
    return render_template_string(ADMIN_HTML, logged_in=False, error="Неверный пароль")

@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect("/admin")

@app.route("/admin/api/users/<int:user_id>/plan", methods=["POST"])
def admin_set_plan(user_id):
    if not session.get("admin"):
        return jsonify(error="unauthorized"), 401
    plan = (request.json or {}).get("plan", "free")
    if plan not in ("free", "paid", "beta"):
        return jsonify(error="invalid plan"), 400
    import sqlite3
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute("UPDATE users SET plan=? WHERE id=?", (plan, user_id))
    conn.commit()
    conn.close()
    return jsonify(ok=True)

@app.route("/admin/api/codes", methods=["POST"])
def admin_api_codes():
    if not session.get("admin"):
        return jsonify(error="unauthorized"), 401
    b = request.json or {}
    plan = b.get("plan", "paid")
    added = []
    import sqlite3
    conn = sqlite3.connect(db.DB_PATH)
    if b.get("generate"):
        n = min(int(b["generate"]), 50)
        for _ in range(n):
            code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))
            try:
                conn.execute("INSERT INTO invite_codes (code, plan) VALUES (?,?)", (code, plan))
                added.append(code)
            except Exception:
                pass
    elif b.get("codes"):
        for code in b["codes"]:
            code = code.strip().upper()
            if code:
                try:
                    conn.execute("INSERT INTO invite_codes (code, plan) VALUES (?,?)", (code, plan))
                    added.append(code)
                except Exception:
                    pass
    conn.commit()
    conn.close()
    return jsonify(added=len(added), codes=added)

# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"\n🚀  Inspo: http://localhost:5055")
    print(f"   Telethon:  {'✓' if HAS_TELETHON else '✗ не установлен'}")
    print(f"   TG сессия: {'✓ есть' if os.path.exists(worker.SESSION_FILE+'.session') else '✗ нужна авторизация'}")
    print(f"   DB:        {db.DB_PATH}\n")
    app.run(port=5055, threaded=True)
