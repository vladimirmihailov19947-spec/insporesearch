"""
worker.py — scraping (YouTube + Telegram) + Claude AI analysis + job runner.
Extracted from the monolith. No Flask imports; reads config from environment.
"""
import uuid, threading, json, re, asyncio, os, time
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import anthropic

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    HAS_TRANSCRIPT = True
except ImportError:
    HAS_TRANSCRIPT = False

try:
    from telethon import TelegramClient
    from telethon.tl.functions.contacts import SearchRequest
    from telethon.tl.types import InputMessagesFilterEmpty
    from telethon.errors import SessionPasswordNeededError
    HAS_TELETHON = True
except ImportError:
    HAS_TELETHON = False
    SessionPasswordNeededError = Exception

# ── Config from env (with legacy hardcoded fallbacks for local dev) ─────────────
YOUTUBE_API_KEY   = os.getenv("YOUTUBE_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
TG_API_ID         = int(os.getenv("TG_API_ID") or 0)
TG_API_HASH       = os.getenv("TG_API_HASH")
SESSION_FILE      = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tg_session")

# ── Scraping limits ────────────────────────────────────────────────────────────
MAX_SEARCH_QUERIES   = 6
MAX_VIDEOS_PER_QUERY = 3
MAX_COMMENTS_PER_VID = 40
MAX_REPLIES_PER_VID  = 30
MAX_COMMENT_CHARS    = 140
TRANSCRIPT_CHARS     = 400
TG_POSTS_PER_CHANNEL = 50
TG_COMMENTS_PER_POST = 12
TG_MAX_CHANNELS      = 4
MAX_TOTAL_COMMENTS   = 280

# ── Shared jobs dict (populated by app.py, mutated here) ──────────────────────
jobs: dict[str, dict] = {}

# ── Telethon event loop (background thread) ────────────────────────────────────
_tg_loop   = asyncio.new_event_loop()
_tg_client = None
_tg_lock   = threading.Lock()

def _start_loop():
    asyncio.set_event_loop(_tg_loop)
    _tg_loop.run_forever()

threading.Thread(target=_start_loop, daemon=True).start()

def tg_run(coro, timeout=60):
    future = asyncio.run_coroutine_threadsafe(coro, _tg_loop)
    return future.result(timeout=timeout)

def get_tg_client():
    global _tg_client
    with _tg_lock:
        if _tg_client is None and HAS_TELETHON:
            _tg_client = TelegramClient(SESSION_FILE, TG_API_ID, TG_API_HASH, loop=_tg_loop)
    return _tg_client

async def _tg_ensure_connected():
    client = get_tg_client()
    if client is None:
        return False
    if not client.is_connected():
        await client.connect()
    return await client.is_user_authorized()

def tg_is_connected() -> bool:
    try:
        return tg_run(_tg_ensure_connected())
    except Exception:
        return False

# ── Helpers ────────────────────────────────────────────────────────────────────
NOISE_RE = re.compile(
    r'^(спасибо|благодарю|класс|молодец|огонь|топ|лайк|дизлайк|первый|'
    r'thanks|great|awesome|nice|good video|супер|подписался|красавчик)',
    re.I
)

def is_noise(text):
    t = text.strip()
    return len(t) < 18 or bool(NOISE_RE.match(t))

def sanitize(s):
    return re.sub(r'[\r\n]+', ' ', s or '').strip()

# ── Telegram auth helpers (used by app.py routes) ─────────────────────────────
_pending_code_hash = {}

async def _tg_send_code(phone):
    client = get_tg_client()
    if not client.is_connected():
        await client.connect()
    result = await client.send_code_request(phone)
    return result.phone_code_hash

async def _tg_sign_in(phone, code, phone_code_hash, password=None):
    client = get_tg_client()
    if not client.is_connected():
        await client.connect()
    try:
        await client.sign_in(phone, code, phone_code_hash=phone_code_hash)
    except SessionPasswordNeededError:
        if password:
            await client.sign_in(password=password)
        else:
            raise SessionPasswordNeededError("2FA required")

async def _tg_search_channels(query, limit=10):
    client = get_tg_client()
    if not client.is_connected():
        await client.connect()
    result = await client(SearchRequest(q=query, limit=limit))
    channels = []
    for chat in result.chats:
        if hasattr(chat, 'username') and chat.username:
            subs = getattr(chat, 'participants_count', None)
            channels.append({'username': chat.username, 'title': chat.title, 'subs': subs})
    return channels

async def _tg_scrape_channel(username, posts_limit=TG_POSTS_PER_CHANNEL,
                              comments_limit=TG_COMMENTS_PER_POST,
                              topic_keywords=None):
    client = get_tg_client()
    if not client.is_connected():
        await client.connect()
    try:
        entity = await client.get_entity(username)
    except Exception:
        return [], []

    kw_lower = [k.lower() for k in (topic_keywords or [])]

    def post_matches(text):
        if not kw_lower:
            return True
        t = text.lower()
        return any(k in t for k in kw_lower)

    posts, matched_posts, all_comments = [], [], []
    async for msg in client.iter_messages(entity, limit=posts_limit,
                                          filter=InputMessagesFilterEmpty()):
        if not msg.text or len(msg.text.strip()) < 15:
            continue
        views     = getattr(msg, 'views', 0) or 0
        reactions = 0
        if msg.reactions:
            reactions = sum(r.count for r in msg.reactions.results)
        post = {'text': msg.text[:600], 'views': views, 'reactions': reactions, 'id': msg.id}
        posts.append(post)
        if post_matches(msg.text):
            matched_posts.append(post)
            if msg.replies and msg.replies.replies > 0 and len(all_comments) < 150:
                try:
                    async for reply in client.iter_messages(entity, reply_to=msg.id,
                                                            limit=comments_limit):
                        if reply.text and len(reply.text.strip()) > 12 and not is_noise(reply.text):
                            all_comments.append({
                                'text':   reply.text[:MAX_COMMENT_CHARS],
                                'likes':  0,
                                'type':   'tg_reply',
                                'source': 'telegram',
                            })
                except Exception:
                    pass

    use_posts = matched_posts if len(matched_posts) >= 5 else posts
    for p in sorted(use_posts, key=lambda x: x['reactions'], reverse=True)[:30]:
        if not is_noise(p['text']):
            all_comments.append({
                'text':   p['text'][:MAX_COMMENT_CHARS],
                'likes':  p['reactions'],
                'type':   'tg_post',
                'source': 'telegram',
            })

    return (matched_posts if len(matched_posts) >= 5 else posts), all_comments

# ── YouTube helpers ────────────────────────────────────────────────────────────
def get_transcript(vid_id):
    if not HAS_TRANSCRIPT:
        return ""
    try:
        parts = YouTubeTranscriptApi.get_transcript(vid_id, languages=["ru","ru-RU","en"])
        return " ".join(p["text"] for p in parts)[:TRANSCRIPT_CHARS]
    except Exception:
        return ""

def expand_query(client_ai, user_query, topic_count, system_prompt=""):
    kwargs = dict(
        model="claude-sonnet-4-6", max_tokens=800,
        messages=[{"role":"user","content":
            f"Запрос для ресёрча:\n{user_query}\n\n"
            "Сгенерируй 10 коротких поисковых запросов на русском как реальные пользователи YouTube.\n"
            f"Если указано кол-во тем — верни число, иначе {topic_count}.\n"
            "Если указан минимум просмотров — верни число, иначе 0.\n\n"
            "Также определи:\n"
            "TG_NICHE — основная ниша/сфера (1-3 слова) для поиска Telegram-каналов.\n"
            "  Пример: 'арбитраж трафика', 'похудение', 'крипто', 'маркетинг'\n"
            "TG_KEYWORDS — 3-5 ключевых слов темы через | для фильтрации постов внутри каналов.\n"
            "  Пример для 'влияние ИИ на арбитраж': нейросети|ИИ|ChatGPT|автоматизация|AI\n\n"
            "Ответь ТОЛЬКО:\n"
            "QUERIES: запрос1|запрос2|...|запрос10\n"
            f"TOPIC_COUNT: {topic_count}\n"
            "MIN_VIEWS: 0\n"
            "TG_NICHE: ниша\n"
            "TG_KEYWORDS: слово1|слово2|слово3"}])
    if system_prompt:
        kwargs["system"] = system_prompt
    resp = _api_call_with_retry(client_ai, kwargs)
    _u = resp.usage; print(f"[tokens] expand_query  in={_u.input_tokens} out={_u.output_tokens} total={_u.input_tokens+_u.output_tokens}")
    txt = resp.content[0].text.strip()
    queries, tc, mv, tg_niche, tg_keywords = [], topic_count, 0, "", []
    for line in txt.splitlines():
        if line.startswith("QUERIES:"):
            queries = [q.strip() for q in line[8:].split("|") if q.strip()][:10]
        elif line.startswith("TOPIC_COUNT:"):
            try: tc = int(line[12:].strip())
            except: pass
        elif line.startswith("MIN_VIEWS:"):
            try: mv = int(line[10:].strip())
            except: pass
        elif line.startswith("TG_NICHE:"):
            tg_niche = line[9:].strip()
        elif line.startswith("TG_KEYWORDS:"):
            tg_keywords = [k.strip() for k in line[12:].split("|") if k.strip()]
    if not queries:
        base = user_query.split(",")[0].strip()[:50]
        queries = [base, base+" заработок", base+" обучение", base+" новичок"]
    if not tg_niche:
        tg_niche = user_query.split(",")[0].strip()[:40]
    return queries, tc, mv, tg_niche, tg_keywords

def collect_yt(youtube, queries, min_views, upd_fn,
               max_queries=None, max_vids=None, max_comments=None):
    if max_queries  is None: max_queries  = MAX_SEARCH_QUERIES
    if max_vids     is None: max_vids     = MAX_VIDEOS_PER_QUERY
    if max_comments is None: max_comments = MAX_COMMENTS_PER_VID
    seen, videos = set(), []
    for qi, q in enumerate(queries[:max_queries]):
        upd_fn(None, f"YouTube: ищу «{q}» ({qi+1}/{min(len(queries),max_queries)})...", "")
        try:
            sr = youtube.search().list(q=q, part="id,snippet", type="video",
                relevanceLanguage="ru", regionCode="RU",
                maxResults=10, order="relevance").execute()
        except HttpError:
            continue
        ids = [i["id"]["videoId"] for i in sr.get("items",[]) if i["id"]["videoId"] not in seen]
        if not ids:
            continue
        try:
            stats = youtube.videos().list(part="statistics,snippet", id=",".join(ids)).execute()
        except HttpError:
            continue
        added = 0
        for item in stats.get("items",[]):
            s,sn,vid_id = item["statistics"], item["snippet"], item["id"]
            views = int(s.get("viewCount",0))
            cmts  = int(s.get("commentCount",0))
            if views >= min_views and cmts > 0 and vid_id not in seen:
                seen.add(vid_id)
                videos.append({"id":vid_id,"title":sn.get("title",""),
                    "channel":sn.get("channelTitle",""),
                    "description":sn.get("description","")[:600],
                    "tags":sn.get("tags",[])[:25],
                    "views":views,"comments":cmts,
                    "transcript":"","has_transcript":False,"source":"youtube"})
                added += 1
                if added >= max_vids:
                    break

    max_total_vids = max_queries * max_vids
    videos.sort(key=lambda x: x["views"], reverse=True)
    videos = videos[:max_total_vids]

    for vi, v in enumerate(videos):
        t = get_transcript(v["id"])
        v["transcript"] = t; v["has_transcript"] = bool(t)
        upd_fn(None, f"YouTube субтитры {vi+1}/{len(videos)}: {v['title'][:35]}...", "")

    comments = []
    for vi, video in enumerate(videos):
        vc, vr, tids = [], [], []
        page = None
        while len(vc) < max_comments:
            try:
                r = youtube.commentThreads().list(
                    part="snippet,replies", videoId=video["id"],
                    maxResults=100, pageToken=page,
                    textFormat="plainText", order="relevance").execute()
            except HttpError:
                break
            for item in r.get("items",[]):
                sn = item["snippet"]["topLevelComment"]["snippet"]
                text = sn.get("textDisplay","").strip()
                if text and not is_noise(text):
                    vc.append({"text":text[:MAX_COMMENT_CHARS],
                               "likes":sn.get("likeCount",0),
                               "type":"comment","source":"youtube"})
                if item["snippet"].get("totalReplyCount",0) > 0:
                    tids.append(item["id"])
            page = r.get("nextPageToken")
            if not page: break

        for tid in tids:
            if len(vr) >= MAX_REPLIES_PER_VID: break
            try:
                rr = youtube.comments().list(part="snippet", parentId=tid,
                    maxResults=50, textFormat="plainText").execute()
            except HttpError:
                continue
            for item in rr.get("items",[]):
                sn = item["snippet"]
                text = sn.get("textDisplay","").strip()
                if text and not is_noise(text):
                    vr.append({"text":text[:MAX_COMMENT_CHARS],
                               "likes":sn.get("likeCount",0),
                               "type":"reply","source":"youtube"})

        comments.extend(vc + vr)
        pct = 20 + int((vi+1)/len(videos)*30)
        upd_fn(pct, f"YouTube комменты {vi+1}/{len(videos)}: «{video['title'][:35]}»",
               f"Комм: {len(vc)} | Ответы: {len(vr)} | Всего YT: {len(comments)}")

    return videos, comments

# ── Analysis ───────────────────────────────────────────────────────────────────
def _cap_comments(all_comments, max_total=None):
    if max_total is None: max_total = MAX_TOTAL_COMMENTS
    yt = sorted([c for c in all_comments if c["source"]=="youtube"],
                key=lambda x: x["likes"], reverse=True)
    tg = sorted([c for c in all_comments if c["source"]=="telegram"],
                key=lambda x: x["likes"], reverse=True)
    if yt and tg:
        half = max_total // 2
        return yt[:half] + tg[:half]
    return (yt or tg)[:max_total]

def analyze_deep_insights(client_ai, user_query, all_comments):
    """Extract audience questions and language phrases from comments. Returns dict."""
    comments_text = "\n".join(
        f"[{'YT' if c['source']=='youtube' else 'TG'}] {c['text']}"
        for c in all_comments[:300]
    )
    prompt = f"""Ты — аналитик аудитории. Проанализируй комментарии из YouTube и Telegram по теме «{user_query}».

КОММЕНТАРИИ:
{comments_text}

Верни строго JSON (без markdown, без пояснений):
{{
  "questions": [
    {{"text": "точный вопрос из комментария или его суть", "count": 3}},
    ...
  ],
  "lang_phrases": [
    {{"text": "точная фраза/выражение которое использует аудитория"}},
    ...
  ]
}}

Правила:
- questions: топ-20 реальных вопросов/проблем которые задают люди. count = сколько раз встречается похожий вопрос
- lang_phrases: 25 самых сильных фраз/выражений которые САМИ люди используют (не ты). Это заготовки для заголовков и хуков
- Только то что реально есть в комментариях, не выдумывай
- Сортируй questions по count (убывание)"""

    try:
        resp = _api_call_with_retry(client_ai, {
            "model": "claude-3-5-haiku-20241022",
            "max_tokens": 3000,
            "messages": [{"role": "user", "content": prompt}]
        })
        raw = resp.content[0].text.strip()
        raw = re.sub(r'^```(?:json)?\s*', '', raw)
        raw = re.sub(r'\s*```$', '', raw)
        return json.loads(raw)
    except Exception:
        return {"questions": [], "lang_phrases": []}

def _api_call_with_retry(client_ai, kwargs, retries=1, delay=5):
    for attempt in range(retries):
        try:
            with client_ai.messages.stream(**kwargs) as stream:
                return stream.get_final_message()
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as e:
            if attempt < retries - 1:
                print(f"[retry] API error ({e.__class__.__name__}), attempt {attempt+1}/{retries}, waiting {delay}s...")
                time.sleep(delay)
                delay *= 2
            else:
                raise

def analyze(client_ai, user_query, user_format, queries, yt_videos, all_comments,
            tg_channels_used, topic_count, system_prompt="",
            output_format="reels", carousel_count=3, carousel_slides=5):

    all_comments = _cap_comments(all_comments)
    sorted_c = sorted(all_comments, key=lambda x: x["likes"], reverse=True)
    yt_c  = [c for c in sorted_c if c["source"]=="youtube"]
    tg_c  = [c for c in sorted_c if c["source"]=="telegram"]

    comments_block = ""
    if yt_c:
        comments_block += f"\n=== YouTube ({len(yt_c)} записей) ===\n"
        comments_block += "\n".join(
            f"[{c['type']}] {sanitize(c['text'])}" + (f" (👍{c['likes']})" if c["likes"] else "")
            for c in yt_c)
    if tg_c:
        comments_block += f"\n\n=== Telegram ({len(tg_c)} записей) ===\n"
        comments_block += "\n".join(
            f"[{c['type']}] {sanitize(c['text'])}" + (f" (👍{c['likes']})" if c["likes"] else "")
            for c in tg_c)

    vid_blocks = []
    for v in yt_videos:
        b = f"== YT: {sanitize(v['title'])} ({v['views']:,} просм) =="
        if v.get("description"): b += f"\nОписание: {sanitize(v['description'][:250])}"
        if v.get("tags"):        b += f"\nТеги: {', '.join(v['tags'][:12])}"
        if v.get("transcript"):  b += f"\nСубтитры: {sanitize(v['transcript'][:500])}"
        vid_blocks.append(b)
    for ch in tg_channels_used:
        vid_blocks.append(f"== TG: @{ch} ==")
    vids_block = "\n\n".join(vid_blocks)

    fmt_block = f"\nФОРМАТ/НИША АВТОРА: {user_format}" if user_format else ""
    has_both  = bool(yt_c) and bool(tg_c)

    need_carousels = output_format in ("carousels", "both")
    if need_carousels:
        carousel_block = (
            f"\n\nЗатем создай ровно {carousel_count} каруселей "
            f"(по {carousel_slides} слайдов каждая) на основе найденных болей.\n"
            "ФОРМАТ КАРУСЕЛИ (одна строка, без переносов):\n"
            "<<<CAROUSEL>>>ЗАГОЛОВОК|||ЦЕЛЬ|||"
            f"ЗАГОЛ1::ТЕКСТ1__ЗАГОЛ2::ТЕКСТ2__...ЗАГОЛ{carousel_slides}::ТЕКСТ{carousel_slides}"
            "|||ПРИЗЫВ К ДЕЙСТВИЮ|||\n\n"
            "Правила карусели: заголовок слайда — до 8 слов, текст — конкретный и острый.\n"
            f"Разделитель слайдов: __. Разделитель заголовка и текста: ::. Ровно {carousel_count} строк <<<CAROUSEL>>>."
        )
    else:
        carousel_block = ""

    prompt = (
        f"Ты — эксперт по контент-маркетингу. Создай профессиональный контент-бриф.\n\n"
        f"ЗАПРОС: {user_query}{fmt_block}\n"
        f"YOUTUBE ЗАПРОСЫ: {' | '.join(queries)}\n\n"
        f"ИСТОЧНИКИ:\n{vids_block}\n\n"
        f"ДАННЫЕ ДЛЯ АНАЛИЗА:\n{comments_block}\n\n"
        f"ЗАДАЧА: Проанализируй ВСЁ. Найди повторяющиеся боли, вопросы, споры.\n"
        + ("Темы которые встречаются И в YouTube И в Telegram — самые горячие, ставь их первыми.\n" if has_both else "")
        + f"Ранжируй по частоте и накалу. Создай ровно {topic_count} тем.\n\n"
        "ФОРМАТ ОТВЕТА — строго, без отклонений:\n"
        + (
            "<<<TOPIC>>>ЗАГОЛОВОК|||HEAT|||ИСТОЧНИК|||ПОЧЕМУ ГОРЯЧАЯ|||ЦИТАТА1__ЦИТАТА2||||||ФОРМАТ|||\n\n"
            if output_format == "carousels" else
            "<<<TOPIC>>>ЗАГОЛОВОК|||HEAT|||ИСТОЧНИК|||ПОЧЕМУ ГОРЯЧАЯ|||ЦИТАТА1__ЦИТАТА2|||ХУК1__ХУК2__ХУК3|||ФОРМАТ|||\n\n"
        )
        + "ИСТОЧНИК: youtube / telegram / both\n\n"
        + f"Правила: HEAT = 1/2/3. Разделитель полей: |||. Разделитель внутри поля: __.\n"
        + f"НЕТ переносов строк внутри строки. Ровно {topic_count} строк <<<TOPIC>>>."
        + carousel_block
        + "\n\nПоследняя строка:\n<<<META>>>итог одним предложением"
    )

    kwargs = dict(model="claude-sonnet-4-6", max_tokens=4000,
                  messages=[{"role":"user","content":prompt}])
    if system_prompt:
        kwargs["system"] = [{"type":"text","text":system_prompt,
                              "cache_control":{"type":"ephemeral"}}]
    resp = _api_call_with_retry(client_ai, kwargs)
    _u = resp.usage; print(f"[tokens] analyze(content) in={_u.input_tokens} out={_u.output_tokens} total={_u.input_tokens+_u.output_tokens}")
    return parse_response(resp.content[0].text, topic_count)

def parse_response(text, topic_count):
    topics, carousels, meta = [], [], "Анализ завершён"
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("<<<META>>>"):
            meta = line[10:].strip()
        elif line.startswith("<<<TOPIC>>>"):
            parts = line[11:].split("|||")
            def get(i, d="", _p=parts):
                return _p[i].strip() if i < len(_p) else d
            title = get(0)
            try:    heat = int(re.search(r'\d', get(1) or "2").group())
            except: heat = 2
            source = get(2) if get(2) in ("youtube","telegram","both") else "both"
            why    = get(3)
            quotes = [q.strip() for q in get(4).split("__") if q.strip()][:3]
            hooks  = [h.strip() for h in get(5).split("__") if h.strip()][:3]
            fmt    = get(6)
            if title:
                topics.append({"title":title,"heat":heat,"source":source,
                                "why":why,"quotes":quotes,"hooks":hooks,
                                "format":fmt})
        elif line.startswith("<<<CAROUSEL>>>"):
            parts = line[14:].split("|||")
            def cget(i, d="", _p=parts):
                return _p[i].strip() if i < len(_p) else d
            title = cget(0); goal = cget(1)
            slides_raw = cget(2); cta = cget(3)
            slides = []
            for s in slides_raw.split("__"):
                s = s.strip()
                if not s: continue
                if "::" in s:
                    stitle, stext = s.split("::", 1)
                    slides.append({"title": stitle.strip(), "text": stext.strip()})
                else:
                    slides.append({"title": "", "text": s})
            if title:
                carousels.append({"title":title,"goal":goal,"slides":slides,"cta":cta})
    return {"topics":topics[:topic_count], "carousels":carousels, "meta":meta}

def analyze_research(client_ai, user_query, queries, yt_videos, all_comments,
                     tg_channels_used, system_prompt="", user_format=""):
    all_comments = _cap_comments(all_comments)
    sorted_c = sorted(all_comments, key=lambda x: x["likes"], reverse=True)
    yt_c  = [c for c in sorted_c if c["source"] == "youtube"]
    tg_c  = [c for c in sorted_c if c["source"] == "telegram"]

    comments_block = ""
    if yt_c:
        comments_block += f"\n=== YouTube ({len(yt_c)} записей) ===\n"
        comments_block += "\n".join(
            f"[{c['type']}] {sanitize(c['text'])}" + (f" (👍{c['likes']})" if c["likes"] else "")
            for c in yt_c)
    if tg_c:
        comments_block += f"\n\n=== Telegram ({len(tg_c)} записей) ===\n"
        comments_block += "\n".join(
            f"[{c['type']}] {sanitize(c['text'])}" + (f" (👍{c['likes']})" if c["likes"] else "")
            for c in tg_c)

    vid_blocks = []
    for v in yt_videos:
        b = f"== YT: {sanitize(v['title'])} ({v['views']:,} просм) =="
        if v.get("description"): b += f"\nОписание: {sanitize(v['description'][:200])}"
        if v.get("transcript"):  b += f"\nСубтитры: {sanitize(v['transcript'][:400])}"
        vid_blocks.append(b)
    for ch in tg_channels_used:
        vid_blocks.append(f"== TG: @{ch} ==")
    vids_block = "\n\n".join(vid_blocks)

    sources_str = " + ".join(filter(None, [
        f"YouTube ({len(yt_c)} записей)" if yt_c else "",
        f"Telegram ({len(tg_c)} записей)" if tg_c else "",
    ]))

    fmt_block = f"\nФОРМАТ/НИША АВТОРА: {user_format}" if user_format else ""
    prompt = (
        f"Ты — аналитик рынка. Задача: глубокий анализ аудитории.\n\n"
        f"НИША/ЗАПРОС: {user_query}{fmt_block}\n"
        f"ИСТОЧНИКИ: {sources_str}\n"
        f"ЮТУБ-ЗАПРОСЫ: {' | '.join(queries)}\n\n"
        f"ВИДЕО И КАНАЛЫ:\n{vids_block}\n\n"
        f"КОММЕНТАРИИ АУДИТОРИИ:\n{comments_block}\n\n"
        "ЗАДАЧА: Проанализируй ВСЕ комментарии. Сгруппируй реальные запросы аудитории "
        "по кластерам: БОЛЬ (проблема, фрустрация), ПОТРЕБНОСТЬ (чего не хватает, что ищут), "
        "ЖЕЛАНИЕ (мечта, идеальный результат). "
        "Ранжируй от самых часто упоминаемых к редким. "
        "Для каждого пункта — конкретное кол-во упоминаний/комментариев.\n\n"
        "ФОРМАТ ОТВЕТА — строго, без отклонений:\n"
        "<<<NEED>>>ЗАГОЛОВОК|||боль/потребность/желание|||~X упоминаний|||ОПИСАНИЕ — глубокий анализ: что именно болит, как это проявляется, какие паттерны видны в комментах, какими словами люди это описывают (3-4 предложения)|||ЦИТАТА1__ЦИТАТА2__ЦИТАТА3|||ВЫВОД: что это говорит об аудитории — её страхи, желания, триггеры (1-2 предложения)|||\n\n"
        "Правила: разделитель полей: |||. Разделитель цитат: __. "
        "НЕТ переносов строк внутри строки. Минимум 10-15 строк <<<NEED>>>.\n"
        "Сортируй строго по убыванию частоты упоминаний.\n\n"
        "Последняя строка:\n"
        "<<<META>>>Общий вывод о рынке: что реально нужно этой аудитории (2-3 предложения)"
    )

    kwargs = dict(model="claude-sonnet-4-6", max_tokens=4000,
                  messages=[{"role": "user", "content": prompt}])
    if system_prompt:
        kwargs["system"] = [{"type":"text","text":system_prompt,
                              "cache_control":{"type":"ephemeral"}}]
    resp = _api_call_with_retry(client_ai, kwargs)
    _u = resp.usage; print(f"[tokens] analyze(research) in={_u.input_tokens} out={_u.output_tokens} total={_u.input_tokens+_u.output_tokens}")
    return parse_research_response(resp.content[0].text)

def parse_research_response(text):
    needs, meta = [], "Анализ завершён"
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("<<<META>>>"):
            meta = line[10:].strip()
        elif line.startswith("<<<NEED>>>"):
            parts = line[10:].split("|||")
            def get(i, d="", _p=parts):
                return _p[i].strip() if i < len(_p) else d
            title  = get(0); ntype = get(1); count = get(2)
            desc   = get(3)
            quotes  = [q.strip() for q in get(4).split("__") if q.strip()][:3]
            insight = get(5)
            if title:
                needs.append({"title":title,"type":ntype,"count":count,
                               "desc":desc,"quotes":quotes,"insight":insight})
    return {"needs": needs, "research_meta": meta}

# ── Job runner ─────────────────────────────────────────────────────────────────
def run_job(job_id, user_query, user_format, min_views, topic_count, tg_channels_input,
            system_prompt="", output_format="reels", carousel_count=3, carousel_slides=5,
            mode="content", source_filter="both", depth="fast",
            user_id=None, cache_key=None, on_done=None):
    """
    Main background job. on_done(job_id, result_dict) is called when status=done.
    user_id and cache_key are passed so app.py can save history + cache.
    """
    j = jobs[job_id]
    def upd(pct, msg, stat=""):
        if pct is not None: j["pct"] = pct
        j["msg"] = msg; j["stat"] = stat

    try:
        client_ai = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        youtube   = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)

        # ── Deep mode limits override ──
        is_deep = (depth == "deep")
        max_queries   = 10 if is_deep else MAX_SEARCH_QUERIES
        max_vids      = 5  if is_deep else MAX_VIDEOS_PER_QUERY
        max_comments  = 50 if is_deep else MAX_COMMENTS_PER_VID
        max_total     = 350 if is_deep else MAX_TOTAL_COMMENTS
        jobs[job_id]["depth"] = depth

        upd(5, "Анализирую запрос и генерирую поисковые запросы...")
        queries, eff_tc, mv_override, tg_niche, tg_keywords = expand_query(
            client_ai, user_query, topic_count, system_prompt)
        if mv_override > 0: min_views = mv_override
        # eff_tc intentionally ignored — user controls topic count
        j["queries"] = queries
        upd(12, f"Запросы готовы. Ниша TG: «{tg_niche}» | Фильтр: {', '.join(tg_keywords[:3])}",
            " | ".join(queries[:3]) + "...")

        # ── Telegram ──
        tg_comments = []; tg_channels_used = []; tg_sources = []
        use_tg = source_filter in ("both", "telegram")

        if use_tg and tg_is_connected():
            upd(None, "Telegram: ищу каналы по теме...", "")
            try:
                found = tg_run(_tg_search_channels(tg_niche, limit=10), timeout=30)
                if len(found) < 3:
                    short_term = tg_niche.split()[0] if tg_niche.split() else tg_niche
                    found2 = tg_run(_tg_search_channels(short_term, limit=10), timeout=30)
                    seen_u = {c["username"] for c in found}
                    found += [c for c in found2 if c["username"] not in seen_u]
                j["tg_channels"] = found[:5]
                auto_usernames = [c["username"] for c in found[:TG_MAX_CHANNELS] if c.get("username")]
                upd(None, f"Telegram: найдено {len(auto_usernames)} каналов автоматически",
                    " | ".join(f"@{u}" for u in auto_usernames[:4]))
            except Exception as e:
                auto_usernames = []
                upd(None, f"Telegram: авто-поиск не дал результатов ({e})", "")

            all_tg_usernames = list(dict.fromkeys(
                [u.lstrip("@") for u in tg_channels_input if u] + auto_usernames
            ))[:TG_MAX_CHANNELS]

            for ci, username in enumerate(all_tg_usernames):
                upd(None, f"Telegram: @{username} ({ci+1}/{len(all_tg_usernames)})...", "")
                try:
                    posts, ch_comments = tg_run(
                        _tg_scrape_channel(username, topic_keywords=tg_keywords), timeout=120)
                    tg_comments.extend(ch_comments)
                    tg_channels_used.append(username)
                    sample = " | ".join(p["text"][:80] for p in posts[:3])
                    tg_sources.append({
                        "title": f"@{username}", "channel": f"Telegram · @{username}",
                        "posts": len(posts), "source": "telegram", "views": 0,
                        "comments": len(ch_comments), "description": "",
                        "tags": [], "transcript": "", "has_transcript": False,
                        "sample_posts": sample,
                    })
                    upd(None, f"✓ @{username}: {len(posts)} постов, {len(ch_comments)} записей",
                        f"Всего TG: {len(tg_comments)}")
                except Exception as e:
                    upd(None, f"✗ @{username}: {e}", "продолжаю...")
        elif use_tg:
            upd(None, "Telegram: не подключён, пропускаю", "")

        # ── YouTube ──
        yt_videos, yt_comments = [], []
        if source_filter in ("both", "youtube"):
            upd(18, "YouTube: собираю видео и комментарии...", "")
            yt_videos, yt_comments = collect_yt(youtube, queries, min_views, upd,
                max_queries=max_queries, max_vids=max_vids, max_comments=max_comments)
        else:
            upd(18, "YouTube: пропускаю (выбран только Telegram)", "")

        if not yt_videos and not tg_comments:
            j.update(status="error", msg="Нет данных — проверьте источники и запрос.")
            return

        all_comments = yt_comments + tg_comments
        all_sources = [{"title":v["title"],"channel":v["channel"],"views":v["views"],
                        "comments":v["comments"],"source":"youtube",
                        "description":v.get("description",""),"tags":v.get("tags",[]),
                        "transcript":v.get("transcript",""),
                        "has_transcript":v.get("has_transcript",False),
                        "posts":0,"sample_posts":""}
                       for v in yt_videos] + tg_sources
        j["sources"] = all_sources

        stats = {
            "yt_videos":   len(yt_videos),
            "yt_comments": len(yt_comments),
            "tg_channels": len(tg_channels_used),
            "tg_comments": len(tg_comments),
        }
        n_yt = len(yt_comments); n_tg = len(tg_comments)
        upd(68, "Анализирую через Claude AI...",
            f"YouTube: {n_yt} записей | Telegram: {n_tg} записей")

        now = __import__('datetime').datetime.now().strftime('%d.%m.%Y %H:%M')

        if mode == "research":
            result = analyze_research(client_ai, user_query, queries,
                                      yt_videos, all_comments, tg_channels_used,
                                      system_prompt=system_prompt,
                                      user_format=user_format)
            lines = [
                "РЕСЁРЧ АУДИТОРИИ", f"Запрос: {user_query}", f"Дата: {now}", "",
                f"YouTube: {len(yt_videos)} видео · {n_yt} записей",
                f"Telegram: {len(tg_channels_used)} каналов · {n_tg} записей", "",
                result.get("research_meta",""), "", "="*60, "",
            ]
            for i, n in enumerate(result.get("needs",[]), 1):
                lines += [f"#{i} [{n['type'].upper()}] {n['title']}",
                          f"Упоминания: {n['count']}", f"{n['desc']}", ""]
                if n.get("quotes"):
                    lines += [f"  - {q}" for q in n["quotes"]] + [""]
                lines.append("-"*40)
            final = dict(status="done", pct=100, msg="Готово!",
                         mode="research", needs=result.get("needs",[]),
                         research_meta=result.get("research_meta",""),
                         topics=[], carousels=[], meta=result.get("research_meta",""),
                         stats=stats, raw_text="\n".join(lines),
                         from_cache=False)
            j.update(final)
        else:
            result = analyze(client_ai, user_query, user_format, queries,
                             yt_videos, all_comments, tg_channels_used, topic_count,
                             system_prompt=system_prompt, output_format=output_format,
                             carousel_count=carousel_count, carousel_slides=carousel_slides)
            lines = [
                "КОНТЕНТ-БРИФ", f"Запрос: {user_query}", f"Дата: {now}", "",
                f"YouTube: {len(yt_videos)} видео · {n_yt} записей",
                f"Telegram: {len(tg_channels_used)} каналов · {n_tg} записей",
                f"Тем в брифе: {len(result['topics'])}", "",
                "ЗАПРОСЫ: " + " | ".join(queries), "", "="*60, "",
            ]
            for i, t in enumerate(result["topics"], 1):
                src_label = {"youtube":"▶ YouTube","telegram":"📱 Telegram","both":"🟣 Оба"}.get(t.get("source","both"),"")
                lines += [f"#{i} {'🔥'*t.get('heat',1)} {t['title']}  [{src_label}]", "",
                          f"Почему горячая: {t['why']}", ""]
                if t.get("quotes"):
                    lines += ["Цитаты:"] + [f"  - {q}" for q in t["quotes"]] + [""]
                lines += ["Хуки:"] + [f"  {j2+1}. {h}" for j2,h in enumerate(t.get("hooks",[]))] + [""]
                if t.get("format"): lines += [f"Формат: {t['format']}", ""]
                lines.append("-"*40 + "\n")
            final = dict(status="done", pct=100, msg="Готово!",
                         mode="content", topics=result["topics"],
                         carousels=result.get("carousels",[]),
                         meta=result["meta"], stats=stats, raw_text="\n".join(lines),
                         from_cache=False, depth=depth)
            j.update(final)

            # Deep mode: extract questions + language
            if is_deep:
                upd(95, "🔬 Глубокий анализ: извлекаю вопросы и язык аудитории...")
                deep_data = analyze_deep_insights(client_ai, user_query, all_comments)
                j["questions"]   = deep_data.get("questions", [])
                j["lang_phrases"] = deep_data.get("lang_phrases", [])

        # Notify app.py to persist cache + history
        if on_done:
            on_done(job_id, j)

        # Auto-cleanup after 2 hours
        def _cleanup():
            import time; time.sleep(7200)
            jobs.pop(job_id, None)
        threading.Thread(target=_cleanup, daemon=True).start()

    except Exception as e:
        import traceback; traceback.print_exc()
        j.update(status="error", msg=str(e))
