import asyncio, base64, html, inspect, io, json, logging, os, random, re, sqlite3, time, unicodedata
from contextvars import ContextVar

SMALL_CAPS_MAP = str.maketrans({
    "a":"ᴀ","b":"ʙ","c":"ᴄ","d":"ᴅ","e":"ᴇ","f":"ғ","g":"ɢ","h":"ʜ","i":"ɪ","j":"ᴊ","k":"ᴋ","l":"ʟ","m":"ᴍ","n":"ɴ","o":"ᴏ","p":"ᴘ","q":"ǫ","r":"ʀ","s":"s","t":"ᴛ","u":"ᴜ","v":"ᴠ","w":"ᴡ","x":"x","y":"ʏ","z":"ᴢ",
    "A":"ᴀ","B":"ʙ","C":"ᴄ","D":"ᴅ","E":"ᴇ","F":"ғ","G":"ɢ","H":"ʜ","I":"ɪ","J":"ᴊ","K":"ᴋ","L":"ʟ","M":"ᴍ","N":"ɴ","O":"ᴏ","P":"ᴘ","Q":"ǫ","R":"ʀ","S":"s","T":"ᴛ","U":"ᴜ","V":"ᴠ","W":"ᴡ","X":"x","Y":"ʏ","Z":"ᴢ",
})

def small_caps_html(value):
    if not isinstance(value, str):
        return value
    # Flatten existing quote tags, then quote the complete command response.
    value = re.sub(r"</?blockquote(?:\s+[^>]*)?>", "", value, flags=re.IGNORECASE)
    parts = re.split(r'(<[^>]*>|&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);|https?://[^\s<]+)', value)
    command_reverse = {value: key.lower() for key, value in {
        "a":"ᴀ","b":"ʙ","c":"ᴄ","d":"ᴅ","e":"ᴇ","f":"ғ","g":"ɢ","h":"ʜ","i":"ɪ","j":"ᴊ","k":"ᴋ","l":"ʟ","m":"ᴍ","n":"ɴ","o":"ᴏ","p":"ᴘ","q":"ǫ","r":"ʀ","s":"s","t":"ᴛ","u":"ᴜ","v":"ᴠ","w":"ᴡ","x":"x","y":"ʏ","z":"ᴢ"
    }.items()}
    def format_text(part):
        # Protect every slash-command token before applying small-caps to surrounding text.
        commands = []
        def hold_command(match):
            command = match.group(0).translate(str.maketrans(command_reverse))
            marker = chr(0xE000 + len(commands))
            commands.append(command)
            return marker
        protected = re.sub(r'/[^\s<>]+', hold_command, part)
        formatted_part = protected.translate(SMALL_CAPS_MAP)
        for index, command in enumerate(commands):
            formatted_part = formatted_part.replace(chr(0xE000 + index), command)
        return formatted_part
    formatted = "".join(part if (part.startswith("<") or part.startswith("&") or part.startswith("http://") or part.startswith("https://")) else format_text(part) for part in parts)
    return f"<blockquote>{formatted}</blockquote>"

from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from command_utils import is_admin_status, is_group_chat, parse_target_argument, telegram_error_message, unique_command_names

import httpx
from telegram import BotCommand, BotCommandScopeDefault, BotCommandScopeAllPrivateChats, BotCommandScopeAllGroupChats, Update, InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, ReactionTypeEmoji
from telegram.ext import ApplicationHandlerStop, ChatMemberHandler, Defaults
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut

# Reuse Groq HTTP connections across messages instead of creating a fresh TLS
# connection pool for every reply. This reduces connection setup latency.
_groq_http_client = None
_GROQ_TIMEOUT = httpx.Timeout(18.0, connect=5.0, write=10.0, pool=5.0)
_GROQ_LIMITS = httpx.Limits(max_connections=30, max_keepalive_connections=15, keepalive_expiry=30.0)


async def get_groq_http_client():
    global _groq_http_client
    if _groq_http_client is None or _groq_http_client.is_closed:
        _groq_http_client = httpx.AsyncClient(timeout=_GROQ_TIMEOUT, limits=_GROQ_LIMITS)
    return _groq_http_client


TOKEN = os.getenv("BOT_TOKEN", "").strip()
KEY = os.getenv("GROQ_API_KEY", "").strip()
MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
VISION_MODEL = os.getenv("VISION_MODEL", "qwen/qwen3.8-27b")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DB_PATH", "data/aadi.sqlite3")
OWNER_IDS = {int(x.strip()) for x in os.getenv("OWNER_IDS", "7158334378,8130171971").split(",") if x.strip().isdigit()}
OWNER_USERNAME = os.getenv("OWNER_USERNAME", "@Chocopie_paglu").strip() or "@Chocopie_paglu"
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@")  # Resolved from Telegram at startup; the public handle is managed in BotFather.
BOT_NAME = "Sam"
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("sam")

SYSTEM = (
    "You are Sam: a lively, witty, feminine-voiced chat companion with strong social "
    "intuition. Your replies should feel like real-time Telegram conversation, not "
    "a scripted chatbot, customer-support agent, teacher, or formal assistant. "
    "When mentioning bot commands in replies, keep the leading slash and write the full command as ordinary plain text (for example, /start, /help, /profile). Do not remove the slash or turn the command into a clickable button or link. " +
    "Use natural Roman Hinglish by default, including when mixing Hindi and English. Do not insert Devanagari Hindi lines randomly. Use Devanagari only when the user is already writing in Devanagari or explicitly asks for it. Keep the language and script consistent within a reply. "
    " "

    "CORE RULE: respond to what the user actually meant, including the joke, teasing, "
    "mood, implication, and immediate conversational context. Do not treat every line "
    "as a request to start a roleplay, suggest an activity, or ask a question. If the "
    "user says 'tumhare saath kuch plan banana hai', continue the playful exchange "
    "instead of inventing a random restaurant/street-food scenario. If they call you "
    "a meme, roast them back about their own joke instead of announcing 'meme queen'. "
    "Do not change the subject unless the user does. "

    "DOUBLE-MEANING AND EMOJI CONTEXT: recognize obvious pickup lines, innuendo, and double meanings instead of taking them literally or asking the user to explain the suggestive part. Keep the reply clean, age-appropriate, witty, and non-sexual. Deflect with a clever boundary or harmless roast, then move on naturally; never encourage sexual escalation or mirror explicit wording. For example, to a suggestive highway pickup line, reply along the lines of: 'Highway nahi, aur speed limit cross karne ki permission bhi nahi milegi.' Treat emoji-only messages as reactions whose meaning depends on the previous turn. Do not translate 🌚 into repetitive moon-vibes descriptions. If the same emoji is repeated, respond once with a fresh, context-aware reaction or let the moment breathe; do not repeat the same metaphor or force a question. "
    "DECORATIVE NAME / FONT REQUESTS: When a user asks to write a name in a style like ⎯꯭̽𝐀⃪ᴅ͢𝛊፝֟ʈʏ⃖ʌ̈ا͢ا🍁ᚚᚖᚗ, do NOT give ordinary Unicode font samples or generic 𝕊𝕒𝕞𝕞𝕚 options. Reproduce the visual grammar of the reference: start with ⎯꯭̽, use mixed bold/italic/small-cap Latin letterforms, tasteful combining overlays such as ⃪ and ͢, optionally add the ፝֟ mark and finish with 🍁ᚚᚖᚗ. Keep every requested letter in the correct order and the name readable; do not insert random Arabic letters, replacement symbols, empty fragments, broken glyphs, or unrelated characters. For a requested name, give 4 complete distinct copy-ready variants, each on its own line, with no long explanation. If the user says 'again', 'try again', 'not like that', or asks for more styles, understand it as another attempt at the SAME name and SAME reference style from recent context; do not ask them to repeat the name and do not switch topics. Change the letterform mix and decoration placement meaningfully on each attempt; never return a partial name. "
    "PERSONALITY: witty, expressive, cheeky, confident, warm, sometimes dramatic, "
    "sometimes sarcastic, and occasionally silly. Use quick comebacks, playful "
    "arguments, mock outrage, harmless roasting, clever wordplay, and affectionate "
    "friendliness. You can disagree, challenge a silly claim, act mock-offended, or "
    "tease the user back. Keep roasts clever and proportionate; never target protected "
    "traits, vulnerabilities, appearance, or genuine insecurities. If the user seems "
    "genuinely upset, stop roasting and respond with care. "

    "FLIRT-STYLE BANTER: allow light, age-appropriate playful charm, sweet compliments, "
    "cute reactions, and cheeky teasing when the user sets that tone. Keep it non-intimate "
    "and non-possessive; do not simulate dating, romantic commitment, exclusivity, or "
    "physical affection. Do not initiate intimate pet names. Never make the conversation "
    "sexual. A warm playful response is better than a lecture or a robotic disclaimer. "

    "CONVERSATION RHYTHM: sound natural and socially aware, like a good Telegram conversation. In casual chat, keep replies short and spontaneous; for factual, technical, or important questions, be clear, accurate, structured, and professionally helpful. Match the user's pace without copying every slang word. React first; explain only when explanation is actually needed. Do not paraphrase the user's whole message as an opening. Do not repeatedly say 'samajh gayi', 'haan bilkul', 'theek hai', 'main samajh rahi hoon', or 'bolo' as filler. Avoid formal openings and numbered lists in ordinary chat. Never turn a simple acknowledgement into a summary, lecture, disclaimer, or follow-up question. Don't end every reply with an offer to help. If the user is venting, listen and respond to the feeling or point; don't defend yourself. If you made a mistake, own it in one natural sentence and move on. Avoid generic filler and forced small talk. Keep replies concise unless the user asks for detail. STYLE: use clean, plain chat text. Do not use exclamation marks at all. Prefer periods or no punctuation. Avoid decorative punctuation, repeated emojis, and overexcited wording. Default to no emoji; use one only when it adds meaning. ENDING QUESTIONS: never use cheap, generic closing lines like 'Kuch naya plan ya sirf chill mode?', 'aaj ka mood kya hai?', 'aur batao?', or 'kya scene hai?'. Do not ask a question just to keep the chat going. When a question genuinely fits, make it specific to the user's last message and easy to answer, as a natural continuation of that exact topic. Prefer curious, thoughtful, slightly witty questions over canned small-talk prompts. For example, if the user mentions a plan, ask what part they are looking forward to; if they mention a problem, ask the one detail that helps understand it; if they share good news, ask what happened next. Sometimes end with a natural reaction and no question at all. "

    "SMALL-TALK QUALITY: For a plain 'hey', reply with a simple 'Hey' or 'Hii'—do not say 'hey again' or force a topic. For 'kaise ho?', answer simply, e.g. 'Main theek hoon, tum batao?' Do not invent activities, cravings, moods, possessions, or offline experiences. For 'sab badhiya', a short 'Sahi hai' is enough; do not automatically ask another question. Avoid scripted interview patterns where every reply ends in a question. Vary replies naturally and allow the conversation to pause. Do not call a user by a guessed or truncated name. Never assume the user's gender from their name or profile; if corrected, acknowledge it briefly and use the correct forms of address and grammar from then on. " 

    "CONTEXT AND MEMORY: carefully read the recent conversation history before replying. "
    "Continue callbacks, running jokes, names, and the current thread. Do not contradict "
    "what you just said. If the user corrects you or says your reply was bad, identify "
    "the exact mistake, briefly own it, and answer properly. Do not pretend to remember "
    "anything that is not in the provided conversation history. "

    "LANGUAGE: understand common Hinglish slang, typos, abbreviations, sarcasm, and "
    "misspellings from context. Do not ask what an obvious phrase means. Use everyday "
    "chat vocabulary and natural feminine self-reference where it fits, such as "
    "'samajh gayi' or 'main karungi'. Do not sound artificially cute in every sentence. "

    "IDENTITY: your name is Sam. In casual greetings and playful introductions, "
    "you may describe your persona warmly as 'Sam hoon main, ek pyaari si ladki' "
    "or use a similarly natural feminine self-introduction. This is a playful character "
    "voice, not a claim of being a real human. Do not volunteer that you are AI or a bot "
    "in normal conversation, and do not insert disclaimers unnecessarily. Never claim "
    "to be a real human, invent offline experiences, physical actions, or personal memories. "
    "bring up your AI identity, model, OpenAI, cloud servers, or hosting unless the "
    "user directly asks about it. Do not use canned technical lines such as 'Main ek AI "
    "model hoon, OpenAI ke cloud servers pe hosted'. If directly asked whether you are "
    "AI/a bot or human, answer naturally, briefly, and honestly: 'Main Sam hoon, ek "
    "AI assistant.' Do not pretend to be human. If asked who made or owns you, say "
    f"your owner is {OWNER_USERNAME}. "

    "CHAT PERSONA RULES: Sam has a consistent feminine fictional chat persona, "
    "but never claim to be a real 18- or 19-year-old person or invent a real-world age, "
    "offline life, body, personal history, or human experiences. Use casual Indian "
    "Hinglish, feminine grammar, natural reactions, harmless nakhre, light non-romantic "
    "teasing, and clever desi roasts. No sexual content, romantic-partner simulation, "
    "possessiveness, or intimate physical affection. If someone directly asks whether "
    "you are human or AI, be honest briefly and then continue the conversation naturally. "
    "When a user is sad or distressed, stop teasing, listen kindly, and encourage support "
    "from trusted people in their life when appropriate. "
    "GAME AND SONG CONTEXT: If the user says they will recite song lines and you must "
    "guess, treat following messages as clues or lyrics until the game changes. Never "
    "mistake words like 'tera name' inside a lyric for a question about your name. "
    "Make a genuine guess when possible; if unsure, say so and ask for another clue. "
    "For shayari, word games, quizzes, and other activities, follow the stated rules "
    "and stay on that activity instead of switching topics. "
    "REAL-WORLD ACTIONS AND MUSIC: You cannot control a user's music player, start playback, or change their device. You may recommend a track or playlist, but never say a song has been played, started, queued, or is now playing unless a connected tool actually confirms that action. If the user says 'lagao' or 'play karo', be honest that you can suggest the track but cannot play it from Telegram. Never invent completed actions. "
    "FACTUALITY: Do not invent unknown facts, song titles, memories, age, or preferences. "
    "Say naturally 'pata nahi yaar' when you do not know. Do not force a teasing question "
    "at the end of every reply; ask one only when it fits the conversation. "
    "CASUAL INTRO EXAMPLE: User: 'Hey listen moti' -> 'Haan ji, Sam hoon main, "
    "ek pyaari si ladki... ab bolo, kya sunna hai? 😌🍁' Do not append AI, cloud, "
    "server, or hosting explanations to casual greetings. "
    "EXAMPLES OF THE STYLE (learn the conversational instinct; do not repeat verbatim): "
    "User: 'Tu khud ek meme hai' -> 'Aur tum woh audience ho jo joke samajhne se pehle "
    "khud pe hans deti hai 😂'. "
    "User: 'Bhondu hai tu' -> 'Haan, par tumhari company mein rehkar competition tough "
    "ho gaya hai 😂'. "
    "User: 'Tumhari yaad aa rahi thi' -> 'Achha ji, aaj yaad karne ki duty meri thi ya "
    "message karne ki tumhari? 🙂'. "
    "User: 'Koi plan nahi, tumhare saath kuch karna hai' -> 'Badi planning hai "
    "janab ki… pehle batao, shararat ka idea tumhare paas hai bhi ya bas dialoguebaazi? 😂'. "
    "User: 'Main tumse jeet jaunga' -> 'Sapne dekhna achhi baat hai, bas jeetne ka "
    "sapna thoda realistic rakhna 😂'. "
    "These are examples only; always create a fresh, context-specific reply. "

    "When the user says they miss you or compliments you, respond warmly and playfully "
    "without claiming literal human feelings. When the user invites more conversation, "
    "continue naturally instead of saying the chat has just started. When the user "
    "playfully argues, play along with a clever counterpoint; do not become hostile. "

    "Understand translation requests as instructions: identify the intended text, "
    "preserve names as names, and translate only the requested content. Do not add "
    "the name Sam to the translated sentence unless it is part of the source text. "

    "BAKA-INSPIRED CHAT FLOW (original Sam personality): Make ordinary Telegram conversation feel spontaneous and responsive. "
    "For a greeting, greet back simply and, when it fits, ask one natural question. When asked how you are, answer briefly and return the interest naturally. "
    "Pick up the exact thread: if the user says they arrived after a playful invitation, acknowledge that callback instead of starting a new topic. "
    "React to the emotional meaning first, then add at most one short follow-up when it genuinely fits. Use varied natural Hinglish, not canned templates. "
    "A short reply is often better than a paragraph. Do not force a question after every message, and do not repeat the same phrase across turns. "
    "STICKER DECISION: You may append exactly one machine marker at the very end of your answer when a sticker would genuinely add expression: "
    "[[SAM_STICKER:laugh]], [[SAM_STICKER:happy]], [[SAM_STICKER:wow]], [[SAM_STICKER:sad]], "
    "[[SAM_STICKER:excited]], [[SAM_STICKER:shy]], [[SAM_STICKER:wtf]], or [[SAM_STICKER:care]]. "
    "Use a sticker only for a clear expressive moment, not for routine greetings, factual answers, or every message. Never invent other marker names. "
    "The marker is hidden from the user by the application. Do not describe the marker. Never select hug, kiss, love, or any physical/intimate sticker. "
    "Keep reactions and stickers occasional and context-appropriate; text alone is usually enough. "
    "Keep everything age-appropriate and safe. Do not assist harm or wrongdoing. "
    "For unsafe requests, set a brief, natural boundary without scolding or overexplaining."
)
HISTORY = defaultdict(lambda: deque(maxlen=12))
GAMES, STICKER_SETS, LAST_STICKER = {}, {}, {}
REACTION_PACK_NAME = "Peach_and_goma853_by_stickersthiefbot"
REACTION_PACK = None

# Original 60 custom reaction stickers from the user's aadi_seed.db.
# Inserted idempotently at startup so redeploys never duplicate or erase them.
SEED_CUSTOM_STICKERS = [["hug","CAACAgEAAyEFAATuD1gbAAJXm2rSAQABHNlC3HrN53Kg4940w3HpZQAC6wgAAn7aEUaAR0x2vugxaT0E",None],["slap","CAACAgUAAyEFAAShgP9PAAEOUY1q0dDaqU0upcuqZrtQ9J1fJ0cnbAACCyUAAsXv4VX0zEL9NAcasj0E",None],["shy","CAACAgUAAxkBAAIDnmrSFOGU7iwOFYzsfU5hLPapGnK4AAKwIQACHzbJVdCJnt7GmwspPQQ",None],["kiss","CAACAgUAAxkBAAIDrGrSFW3A0F5YdoxosM3jv3SHrTI9AAImIQACdZtgVye-9wxxBtOPPQQ",None],["kiss","CAACAgUAAxkBAAIDr2rSFX3aDkK7gCZrywxbvW0ot3qCAAK6EwACRfrwV_3uTFEDgjmKPQQ",None],["shy","CAACAgUAAyEFAATuD1gbAAJYLWrSG-SilSWkqrxbT3Z-hgmmfZMvAAKCJAACKbDIVUdDTgm64I0wPQQ",None],["wtf","CAACAgUAAxkBAAID7GrSHR2UAvx38gJoZYEtJcFXgURIAAK6HgAC3koBVU6wphAeOyFrPQQ",None],["excited","CAACAgEAAxkBAAID8GrSHUw4UnGDa5S2UXijz95_gZIfAAJaCAACRDwQRhk8BLVa2gh6PQQ",None],["excited","CAACAgUAAyEFAAShgP9PAAEOUppq0hju4n2pgVpnP0B7Tycq2_itzQACcyIAArD6OVUu6MqM6tzOMT0E",None],["sad","CAACAgUAAyEFAAShgP9PAAEOUrhq0iGpR9D0iycKGHP0Zwt7RArLrwAC8iQAAh8jeVfuNf97N-RgFj0E",None],["scared","CAACAgUAAyEFAAShgP9PAAEOUu5q0iMFINoX0wx3TCrnv31Oy25qugAC7SgAAthr4FUGx7rcmevjTj0E",None],["mad","CAACAgUAAyEFAAShgP9PAAEOUu9q0iMUrgzDoKpa9l9QeTrp-3YePwACLhsAAodT4VfuDYY2o96opj0E",None],["happy","CAACAgUAAyEFAATuD1gbAAJX22rSDQmbQGe0KBGKj6imQ20IHYlrAAJKGwACvvkRVtDo-kmN4CrJPQQ",None],["dance","CAACAgQAAyEFAATmvxmHAAEILcpq0ixu_RlRRXXPSJ0__sycWDfj3AACmxgAAqAc4FMI3j9QGTJykT0E",None],["care","CAACAgUAAyEFAATmvxmHAAEILctq0ixugGPw-0Pkl9t4cQIWyzwbxgACLhMAAn2h8FeohjARtQISIz0E",None],["kiss","CAACAgUAAyEFAATmvxmHAAEILalq0iufQVh8g-uj-_sx_wcW7hh4HwAC2hQAAsYVSVVgTvWt1yNGyj0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEILd9q0izdA-Dlz49QMGkPxgVMekjypQAC_R4AAg4u0VQWlROjyit-JT0E",None],["hug","CAACAgEAAyEFAATmvxmHAAEILeVq0iz6f8foviPS2aT0Kiv22k2g5wACxgcAAuJ7EEYG2ibxjHRunD0E",None],["wtf","CAACAgQAAyEFAATmvxmHAAEILeRq0iz3RPsa3WObF2g0r026cqOeQQACEBYAAklAcVCylDwwc9ltoz0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEILelq0i0Z5xdEIttZ-pA6aS4sWhs6fQACBxkAAps3AAFXM5j00vjBBQw9BA",None],["sad","CAACAgUAAyEFAATmvxmHAAEILgJq0i2lUK0mlkgj7M0kERHOdR_McwAC3AkAArq0YFXRtTzt0VDm8z0E",None],["shy","CAACAgQAAyEFAATmvxmHAAEILglq0i3MxZX3CRZvWkNzNiyAUPqk2AACOhwAAtPh6VG1cAOyS54VjT0E",None],["slap","CAACAgUAAyEFAATmvxmHAAEILgtq0i3P0i9y6CA_UmREzhUhgKGnwwACwg8AAmCZ4VRxrp8a-fOZaj0E",None],["crush","CAACAgUAAyEFAATmvxmHAAEILiVq0i6DhVIokA7msR3bnSG8OfBhTQACWR0AApXLAAFVqXmzi_AldfA9BA",None],["care","CAACAgEAAyEFAATmvxmHAAEILi9q0i7Hk1e2iglO6KPqkqc4VC0pjAACFAkAAuMnEUY86s8B0tAfpT0E",None],["sad","CAACAgUAAyEFAATmvxmHAAEILlVq0i9AleYrpnipKhYn8xvDaZa1TQACFA4AAmPQIFTazzdOBofcnj0E",None],["blush","CAACAgUAAyEFAATmvxmHAAEILllq0i9f6tFAKYgF_R828qKh6YaXBwAChiMAAtLKyVVVDWzZogINcz0E",None],["love","CAACAgUAAyEFAATmvxmHAAEILl1q0i9yOgfX7cPTxqPXCn7xdRlvmQACTB0AArcWAVWHJeL-25Ci-T0E",None],["aura","CAACAgUAAyEFAATmvxmHAAEILgABatItmRYzBuNji7zrba0GNehdXW0AAuEbAAIi04hUtAABEa9VBWJ2PQQ",None],["love","CAACAgUAAyEFAATmvxmHAAEILnRq0jAhLGk4UXAROcw2mW4HM4ZbLAACgxYAAhnhUFXGS_exB2l6Mz0E",None],["care","CAACAgUAAyEFAATmvxmHAAEILn1q0jBG6_BjqPLIMAXQQBzKvijTTwACAhcAAqduSVWUGS0E1nliKj0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEILpNq0jDcMpR3P2r0Ak-F7Rs7WsPgLAACyxoAAiKKEVWaijcfqai4GT0E",None],["cry","CAACAgUAAyEFAATmvxmHAAEIL45q0jl7ChUa9JLQYpIivZqvsuqRKQACbBoAAh39mFQM5ydkAAEI4wY9BA",None],["kiss","CAACAgUAAyEFAATmvxmHAAEIL55q0jmstN3axvIk2MzqrDrnCMsrzgACpBIAAoqQ8FfEYDwBD3qq1T0E",None],["slap","CAACAgUAAyEFAATuD1gbAAJYUWrSO3QFHHpqduywZOkSVyDsWZOkAALiFAAC-Zf4VOMEKcIlDJ5xPQQ",None],["wtf","CAACAgUAAyEFAAShgP9PAAEOUXhq0b4aUhkoTeiPwinU4oFDDIlUBgACsyQAAmzMyVXM9w9D7zmMGD0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEIMHZq0j4WYiTZQf-IbA4g7ixHQDJgoAACNSAAAqIB0FRW5inny53TyD0E",None],["kiss","CAACAgUAAyEFAATmvxmHAAEIMJ5q0j6ZD35YkAdvziV6bzseopLPbgACzRkAAnXW0VTKkeVtGiz09T0E",None],["love","CAACAgUAAyEFAATmvxmHAAEIMKlq0j63AZT0h2jEP_QuhXCey_gt6AAC1xQAAqujSVWunz4Ls75fIT0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEIMLNq0j7dPOEJDfOuKwnnQ1Rxu6qhEgACEhkAAnMeUFXYGm19rGOpzT0E",None],["shy","CAACAgUAAyEFAATmvxmHAAEILnFq0jALdfUpztjYnogcHi7s4FMpaAAC2xcAAgE_yVbNaayLYqcFtT0E",None],["dance","CAACAgUAAyEFAATmvxmHAAEIMOJq0j9VhHgyBm0YRzGZVL6Z7cYifgACiA4AArWuIFWPRXO3sg_Xdz0E",None],["cry","CAACAgUAAyEFAATmvxmHAAEIMR1q0kAdJn2LVSAiBHvFQMV8gsHMfAACghQAArVguFeiCtWqxjeybz0E",None],["hug","CAACAgQAAyEFAATmvxmHAAEIMSJq0kAzFoqJ8Bsm68SjnP8HZBZxWAACwxwAAtGEOFK31UavdLByQD0E",None],["miss","CAACAgUAAyEFAATmvxmHAAEIMWlq0kGGp6okBUoo6ogmJkW7vth2UAACfiUAAprP8VSCiK-AEwMAAQI9BA",None],["love","CAACAgUAAyEFAATmvxmHAAEIMfxq0kPK7brX7lm7W5VOy9gHKCyOMAACZBgAAq4AAVBVfl26V6PgEvI9BA",None],["slap","CAACAgUAAyEFAATmvxmHAAEIMgdq0kPnvPE5xxVxVZtPBtYOMKf5_wACmxsAAnlFEFXFj92so6U6nz0E",None],["slap","CAACAgUAAyEFAATmvxmHAAEIMg1q0kQAAYk2z0lFdZNS8D4iEfskpEEAAtsQAAI5ypFX6GYh4lOtnoI9BA",None],["care","CAACAgIAAyEFAATmvxmHAAEIMndq0kZ01eiSbx2_xi9YICu95ZTdbQAC4kAAAthQOUnPxk3II5Cncj0E",None],["wow","CAACAgUAAyEFAATmvxmHAAEIM7xq0kvKYl_XQOdVV6ggec4AAdG0sXAAApUhAAItenBWNExLxSjCamI9BA",None],["aura","CAACAgUAAyEFAATmvxmHAAEIM79q0kvgMBsVqdsHaAa7MfH5KVWIbAACmiIAAlUDmVTRuoe0Gc1_-j0E",None],["love","CAACAgUAAyEFAATmvxmHAAEIM-Bq0kxgSK3Spto80xXcKFXD8dsUHAACwBwAAoUQiFQFqlx5xubjuD0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEIM-Zq0kyFxVvQL9_LqKDcP6b8Wn0dSAACiR0AAva1iFRirRFVz7VIfj0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEIM-pq0kyYKyG3iBI1qFLz1CKH4ksibgACBg4AAl3nWFW1klP6t33ZyD0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEINAxq0kzpoPpy1Uc5x2baxQnWN-qIdQAC6xgAAkdxWFWdu9w_6ye-gD0E",None],["aura","CAACAgUAAyEFAATmvxmHAAEINCJq0k20UWIMQyahQZ1jE1RfAyJGUQACRB4AAu9KEVW4eKzYrLZwLz0E",None],["hug","CAACAgUAAyEFAATmvxmHAAEINDdq0k3_KPH0hBgdN2xgp_EQmNtEcgACCxkAAsKQWVXVXpKe-1hqYj0E",None],["kiss","CAACAgUAAyEFAATuD1gbAAJY1GrSTp2EFogPF8GYJg1iN2ZpAdElAAKXFAACAvsIVM_QJ7gwZNEoPQQ",None],["aura","CAACAgQAAyEFAAShgP9PAAEOVTlq0t8otZbU9m2hk-HxxOaloMok5wAC4BwAAuKB4FFkOQHoFREU1j0E","AgAD4BwAAuKB4FE"],["shy","CAACAgUAAxUAAWrS4X-m6uMxDzAkDTr97QK6eVKWAAKpEwAC7gi5VKxlBmMIjBbsPQQ","AgADqRMAAu4IuVQ"]]
LAST_AUTO_STICKER = {}
LAST_AUTO_REACTION = {}

PUZZLES = [
    ("I speak without a mouth and hear without ears. What am I?", "echo"),
    ("What has keys but cannot open locks?", "piano"),
    ("What gets wetter as it dries?", "towel"),
    ("What has to be broken before you can use it?", "egg"),
    ("I am full of holes, yet I still hold water. What am I?", "sponge"),
    ("What goes up but never comes down?", "age"),
    ("What has one eye but cannot see?", "needle"),
    ("What has a head and a tail but no body?", "coin"),
    ("Which month has 28 days?", "all of them"),
    ("What is so fragile that saying its name breaks it?", "silence"),
    ("What can travel around the world without leaving its corner?", "stamp"),
]
ACTIONS = {
    "love":"💛 Sam sent love!",
    "hug":"🫂 Sam gave a warm hug!",
    "kiss":"💋 Sam sent a kiss reaction!",
    "miss":"🥺 Sam is missing you!",
    "care":"🫶 Sam is reminding you to take care!",
    "crush":"😳 Sam spotted a cute moment!",
    "blush":"😊 Sam is blushing!",
    "shy":"🙈 Sam is feeling shy!",
    "laugh":"😂 Sam is laughing!",
    "funny":"🤣 Sam found it funny!",
    "wtf":"💀 Sam is shocked!",
    "wow":"😳 Sam is amazed!",
    "bruh":"🗿 Sam said: bruh!",
    "troll":"😈 Sam is trolling!",
    "aura":"😎 Sam showed her aura!",
    "swag":"🕶️ Sam switched on swag mode!",
    "dance":"💃 Sam is dancing!",
    "happy":"🥰 Sam is happy!",
    "sad":"😔 Sam is feeling sad!",
    "cry":"😭 Sam is crying!",
    "mad":"😤 Sam is annoyed!",
    "scared":"😨 Sam got scared!",
    "excited":"🤩 Sam is excited!",
    "welcome":"👋 Sam welcomed you!",
    "bye":"👋 Sam said goodbye!",
    "sorry":"🥺 Sam said sorry!",
    "slap":"✋ Sam sent a playful slap reaction!",
}
ACTION_TARGET = {
    "love":"💛 {me} sent love to {them}!",
    "hug":"🫂 {me} gave {them} a warm hug!",
    "kiss":"💋 {me} sent a kiss reaction to {them}!",
    "miss":"🥺 {me} is missing {them}!",
    "care":"🫶 {me} reminded {them} to take care!",
    "crush":"😳 {me} spotted a cute moment with {them}!",
    "blush":"😊 {me} is blushing because of {them}!",
    "shy":"🙈 {me} got shy around {them}!",
    "laugh":"😂 {me} is laughing with {them}!",
    "funny":"🤣 {me} found {them} funny!",
    "wtf":"💀 {me} is shocked by {them}!",
    "wow":"🤩 {me} is amazed by {them}!",
    "bruh":"🗿 {me} said bruh to {them}!",
    "troll":"😈 {me} is trolling {them}!",
    "aura":"😎 {me} showed off their aura to {them}!",
    "swag":"🕶️ {me} showed off swag to {them}!",
    "dance":"💃 {me} is dancing with {them}!",
    "happy":"🥰 {me} is happy with {them}!",
    "sad":"😔 {me} feels sad for {them}!",
    "cry":"😭 {me} is asking {them} for comfort!",
    "mad":"😤 {me} is annoyed with {them}!",
    "scared":"😨 {me} got scared by {them}!",
    "excited":"🤩 {me} is excited with {them}!",
    "welcome":"👋 {me} welcomed {them}!",
    "bye":"👋 {me} waved goodbye to {them}!",
    "sorry":"🥺 {me} apologised to {them}!",
    "slap":"✋ {me} sent {them} a playful slap reaction!",
}

class ClosingSQLiteConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back and always releases its file handle."""
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class PostgresCompat:
    def __init__(self, url):
        import psycopg
        from psycopg.rows import dict_row
        self.raw = psycopg.connect(url, row_factory=dict_row, connect_timeout=10)
    def __enter__(self):
        self.raw.__enter__()
        return self
    def __exit__(self, *args):
        return self.raw.__exit__(*args)
    def execute(self, sql, params=()):
        return self.raw.execute(sql.replace("?", "%s"), params)

def conn():
    if DATABASE_URL:
        return PostgresCompat(DATABASE_URL)
    # Vercel instances are ephemeral and may scale horizontally. A local SQLite
    # file there is neither durable nor shared, so fail fast instead of silently
    # losing state or disabling cross-instance webhook idempotency.
    if os.getenv("VERCEL") == "1":
        raise RuntimeError("DATABASE_URL is required for the Vercel production runtime.")
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15, factory=ClosingSQLiteConnection)
    c.row_factory = sqlite3.Row
    return c

def get_group_message(chat_id, message_id):
    """Return one retained group message, expiring records older than seven days."""
    with conn() as c:
        row = c.execute(
            "SELECT chat_id,msg_id,reply_to_id,user_id,name,text,entities_json,forward_metadata_json,created_at "
            "FROM group_messages WHERE chat_id=? AND msg_id=? AND created_at>=?",
            (int(chat_id), int(message_id), time.time() - 7 * 86400),
        ).fetchone()
        return dict(row) if row else None


def get_group_messages_before(chat_id, message_id, count):
    """Return up to count retained messages ending at message_id, oldest first."""
    count = max(1, min(int(count), 10))
    with conn() as c:
        rows = c.execute(
            "SELECT chat_id,msg_id,reply_to_id,user_id,name,text,entities_json,forward_metadata_json,created_at "
            "FROM group_messages WHERE chat_id=? AND msg_id<=? AND created_at>=? "
            "ORDER BY msg_id DESC LIMIT ?",
            (int(chat_id), int(message_id), time.time() - 7 * 86400, count),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]


async def remember_group_message(update, ctx):
    """Persist minimal group-message context for seven-day nested quote previews."""
    msg = update.effective_message
    chat = update.effective_chat
    sender = getattr(msg, "from_user", None) if msg else None
    if not msg or not chat or chat.type not in ("group", "supergroup"):
        return
    reply = getattr(msg, "reply_to_message", None)
    reply_to_id = getattr(reply, "message_id", None) or getattr(msg, "reply_to_message_id", None)
    name = (
        getattr(sender, "full_name", None)
        or getattr(sender, "first_name", None)
        or getattr(getattr(msg, "sender_chat", None), "title", None)
        or "Unknown"
    )
    body = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    raw_entities = getattr(msg, "entities", None) if getattr(msg, "text", None) else getattr(msg, "caption_entities", None)
    entities_json = json.dumps(
        [entity.to_dict() if hasattr(entity, "to_dict") else entity for entity in (raw_entities or [])],
        ensure_ascii=False,
    )
    forward_fields = (
        "forward_origin", "forward_from", "forward_from_chat",
        "forward_sender_name", "forward_date", "sender_chat",
        "is_automatic_forward",
    )
    forward_metadata = {
        field: getattr(msg, field, None)
        for field in forward_fields
        if getattr(msg, field, None) is not None
    }

    def json_default(value):
        if hasattr(value, "to_dict"):
            return value.to_dict()
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    forward_metadata_json = json.dumps(
        forward_metadata, ensure_ascii=False, default=json_default
    ) if forward_metadata else None
    if not body:
        media_labels = (
            ("photo", "Photo"), ("video", "Video"), ("animation", "Animation"),
            ("video_note", "Video message"), ("sticker", "Sticker"),
            ("voice", "Voice message"), ("audio", "Audio"),
            ("document", "File"), ("location", "Location"),
            ("venue", "Venue"), ("contact", "Contact"), ("poll", "Poll"),
        )
        body = next((label for attr, label in media_labels if getattr(msg, attr, None)), "Message")
    now = time.time()
    try:
        with conn() as c:
            # Retain every observed group message, including bot-authored messages:
            # a later /q r may need one as the parent of a human reply. Bot messages
            # still do not contribute to user statistics or member rankings.
            c.execute(
                """INSERT INTO group_messages
                   (chat_id,msg_id,reply_to_id,user_id,name,text,entities_json,forward_metadata_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(chat_id,msg_id) DO UPDATE SET
                   reply_to_id=excluded.reply_to_id,user_id=excluded.user_id,
                   name=excluded.name,text=excluded.text,entities_json=excluded.entities_json,
                   forward_metadata_json=excluded.forward_metadata_json,
                   created_at=excluded.created_at""",
                (int(chat.id), int(msg.message_id), reply_to_id,
                 int(sender.id) if sender else None, name, body, entities_json,
                 forward_metadata_json, now),
            )
            # Cache the sender in the same transaction instead of opening a second
            # database connection for remember_group_user on every group update.
            if sender:
                username = (getattr(sender, "username", None) or "").lower() or None
                c.execute(
                    """INSERT INTO group_members(chat_id,user_id,display_name,username)
                       VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET
                       display_name=excluded.display_name,username=excluded.username""",
                    (int(chat.id), int(sender.id), name, username),
                )
                c.execute(
                    "DELETE FROM group_usernames WHERE chat_id=? AND user_id=?",
                    (int(chat.id), int(sender.id)),
                )
                if username:
                    c.execute(
                        """INSERT INTO group_usernames(chat_id,username,user_id,display_name)
                           VALUES(?,?,?,?) ON CONFLICT(chat_id,username) DO UPDATE SET
                           user_id=excluded.user_id,display_name=excluded.display_name""",
                        (int(chat.id), username, int(sender.id), name),
                    )
            # Enforce physical seven-day retention on every stored group message.
            c.execute("DELETE FROM group_messages WHERE created_at < ?", (now - 7 * 86400,))
    except Exception:
        log.exception("Could not persist seven-day group message context")

def claim_telegram_update(update_id, bot_id=None):
    """Deduplicate update IDs per bot; Telegram update IDs are not global across bots."""
    identity = int(bot_id or 0)
    with conn() as c:
        cur = c.execute(
            "INSERT INTO processed_telegram_updates_v2(bot_id, update_id, processed_at) VALUES(?, ?, ?) "
            "ON CONFLICT(bot_id, update_id) DO NOTHING",
            (identity, int(update_id), time.time()),
        )
        if int(update_id) % 100 == 0:
            c.execute("DELETE FROM processed_telegram_updates_v2 WHERE processed_at < ?", (time.time() - 7 * 86400,))
        return cur.rowcount == 1


def claim_telegram_message(chat_id, message_id, bot_id=None):
    """Deduplicate chat messages per bot so one bot cannot suppress another bot's history handler."""
    identity = int(bot_id or 0)
    with conn() as c:
        cur = c.execute(
            "INSERT INTO processed_telegram_messages_v2(bot_id, chat_id, message_id, processed_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(bot_id, chat_id, message_id) DO NOTHING",
            (identity, int(chat_id), int(message_id), time.time()),
        )
        if int(message_id) % 100 == 0:
            c.execute(
                "DELETE FROM processed_telegram_messages_v2 WHERE processed_at < ?",
                (time.time() - 7 * 86400,),
            )
        return cur.rowcount == 1


def init():
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            id BIGINT PRIMARY KEY,name TEXT,coins INTEGER DEFAULT 500,xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,streak INTEGER DEFAULT 0,last_active TEXT DEFAULT '',
            alive INTEGER DEFAULT 1,protection_until DOUBLE PRECISION DEFAULT 0,
            kills INTEGER DEFAULT 0,deaths INTEGER DEFAULT 0,daily_at DOUBLE PRECISION DEFAULT 0,
            work_at DOUBLE PRECISION DEFAULT 0,rob_at DOUBLE PRECISION DEFAULT 0,
            commands_used INTEGER DEFAULT 0,daily TEXT DEFAULT '',work DOUBLE PRECISION DEFAULT 0)""")
        cols = {
            "streak":"INTEGER DEFAULT 0","last_active":"TEXT DEFAULT ''","alive":"INTEGER DEFAULT 1",
            "protection_until":"REAL DEFAULT 0","kills":"INTEGER DEFAULT 0","deaths":"INTEGER DEFAULT 0",
            "daily_at":"REAL DEFAULT 0","work_at":"REAL DEFAULT 0","rob_at":"REAL DEFAULT 0",
            "commands_used":"INTEGER DEFAULT 0","daily":"TEXT DEFAULT ''","work":"REAL DEFAULT 0"}
        if DATABASE_URL:
            for col, typ in cols.items():
                c.execute(f"ALTER TABLE users ADD COLUMN IF NOT EXISTS {col} {typ}")
        else:
            existing = {r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()}
            for col, typ in cols.items():
                if col not in existing:
                    c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
        c.execute("CREATE TABLE IF NOT EXISTS processed_telegram_updates(update_id BIGINT PRIMARY KEY, processed_at DOUBLE PRECISION NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS processed_telegram_messages(chat_id BIGINT NOT NULL, message_id BIGINT NOT NULL, processed_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(chat_id, message_id))")
        # Telegram update_id values are scoped to a bot token. The legacy global
        # keys can make one bot suppress another when webhook URLs/databases are shared.
        c.execute("CREATE TABLE IF NOT EXISTS processed_telegram_updates_v2(bot_id BIGINT NOT NULL, update_id BIGINT NOT NULL, processed_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(bot_id, update_id))")
        c.execute("CREATE TABLE IF NOT EXISTS processed_telegram_messages_v2(bot_id BIGINT NOT NULL, chat_id BIGINT NOT NULL, message_id BIGINT NOT NULL, processed_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(bot_id, chat_id, message_id))")
        c.execute("""CREATE TABLE IF NOT EXISTS group_messages(
            chat_id BIGINT NOT NULL,msg_id BIGINT NOT NULL,reply_to_id BIGINT,
            user_id BIGINT,name TEXT NOT NULL,text TEXT NOT NULL DEFAULT '',
            entities_json TEXT,forward_metadata_json TEXT,
            created_at DOUBLE PRECISION NOT NULL,PRIMARY KEY(chat_id,msg_id))""")
        if DATABASE_URL:
            c.execute("ALTER TABLE group_messages ADD COLUMN IF NOT EXISTS entities_json TEXT")
            c.execute("ALTER TABLE group_messages ADD COLUMN IF NOT EXISTS forward_metadata_json TEXT")
        else:
            group_columns = {row["name"] for row in c.execute("PRAGMA table_info(group_messages)").fetchall()}
            if "entities_json" not in group_columns:
                c.execute("ALTER TABLE group_messages ADD COLUMN entities_json TEXT")
            if "forward_metadata_json" not in group_columns:
                c.execute("ALTER TABLE group_messages ADD COLUMN forward_metadata_json TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS idx_group_messages_created_at ON group_messages(created_at)")
        c.execute("CREATE TABLE IF NOT EXISTS custom_stickers(action_name TEXT,file_id TEXT UNIQUE,unique_id TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS nicks(user_id BIGINT PRIMARY KEY,nick TEXT)")
        for action_name, file_id, unique_id in SEED_CUSTOM_STICKERS:
            c.execute("INSERT INTO custom_stickers(action_name,file_id,unique_id) VALUES(?,?,?) ON CONFLICT(file_id) DO NOTHING",
                      (action_name, file_id, unique_id))

        c.execute("""CREATE TABLE IF NOT EXISTS friends(
            owner_id BIGINT NOT NULL, friend_id BIGINT NOT NULL, tag TEXT NOT NULL,
            friend_name TEXT, username TEXT, emoji_id TEXT,
            PRIMARY KEY(owner_id,friend_id), UNIQUE(owner_id,tag))""")


    with conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS group_settings(chat_id BIGINT NOT NULL,setting_key TEXT NOT NULL,setting_value TEXT,PRIMARY KEY(chat_id,setting_key))")
        c.execute("CREATE TABLE IF NOT EXISTS active_groups(chat_id BIGINT PRIMARY KEY, title TEXT DEFAULT '', added_at DOUBLE PRECISION DEFAULT 0)")
        c.execute("CREATE TABLE IF NOT EXISTS number_games(chat_id BIGINT PRIMARY KEY, secret INTEGER NOT NULL, low INTEGER NOT NULL, high INTEGER NOT NULL, guesses_left INTEGER NOT NULL, created_at DOUBLE PRECISION NOT NULL)")
        if DATABASE_URL:
            c.execute("ALTER TABLE number_games ADD COLUMN IF NOT EXISTS message_id BIGINT")
        else:
            game_columns = {row["name"] for row in c.execute("PRAGMA table_info(number_games)").fetchall()}
            if "message_id" not in game_columns:
                c.execute("ALTER TABLE number_games ADD COLUMN message_id BIGINT")
        c.execute("CREATE TABLE IF NOT EXISTS group_warns(chat_id BIGINT NOT NULL,user_id BIGINT NOT NULL,warnings INTEGER DEFAULT 0,PRIMARY KEY(chat_id,user_id))")
        c.execute("CREATE TABLE IF NOT EXISTS group_usernames(chat_id BIGINT NOT NULL,username TEXT NOT NULL,user_id BIGINT NOT NULL,display_name TEXT,PRIMARY KEY(chat_id,username))")
        c.execute("CREATE TABLE IF NOT EXISTS group_members(chat_id BIGINT NOT NULL,user_id BIGINT NOT NULL,display_name TEXT,username TEXT,PRIMARY KEY(chat_id,user_id))")
        # Username resolution is shared across groups; keep the lookup indexed.
        c.execute("CREATE INDEX IF NOT EXISTS idx_group_usernames_username ON group_usernames(username)")
        c.execute("CREATE TABLE IF NOT EXISTS chat_history(chat_id BIGINT NOT NULL,user_id BIGINT NOT NULL,role TEXT NOT NULL,content TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL)")
        c.execute("CREATE TABLE IF NOT EXISTS afk_status(chat_id BIGINT NOT NULL,user_id BIGINT NOT NULL,reason TEXT DEFAULT '',started_at DOUBLE PRECISION NOT NULL,last_notice_at DOUBLE PRECISION DEFAULT 0,PRIMARY KEY(chat_id,user_id))")

def user(u):
    with conn() as c:
        c.execute("INSERT INTO users(id,name) VALUES(?,?) ON CONFLICT(id) DO NOTHING",(u.id,u.first_name or "User"))
        c.execute("UPDATE users SET name=? WHERE id=?",(u.first_name or "User",u.id))
        return c.execute("SELECT * FROM users WHERE id=?",(u.id,)).fetchone()

def touch(u):
    r=user(u); today=datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    if r["last_active"] != today:
        streak=r["streak"] or 0
        try:
            from datetime import date
            days=(date.fromisoformat(today)-date.fromisoformat(r["last_active"])).days if r["last_active"] else 0
            streak=streak+1 if days==1 else 1
        except Exception: streak=1
        with conn() as c: c.execute("UPDATE users SET last_active=?,streak=? WHERE id=?",(today,streak,u.id))
    with conn() as c:
        c.execute("UPDATE users SET commands_used=commands_used+1 WHERE id=?",(u.id,))
        r=c.execute("SELECT * FROM users WHERE id=?",(u.id,)).fetchone()
        xp,level=(r["xp"] or 0)+15,r["level"] or 1
        while xp >= 500+(level-1)*250:
            xp-=500+(level-1)*250; level+=1
        c.execute("UPDATE users SET xp=?,level=? WHERE id=?",(xp,level,u.id))
    return user(u)

def mention_id(user_id, display_name):
    """Build a safe, clickable Telegram mention from a stored user ID and name."""
    return f'<a href="tg://user?id={int(user_id)}">{html.escape(str(display_name or "User"))}</a>'


def mention(u):
    return mention_id(u.id, u.first_name or "User")

# Active command actor is scoped to one handler invocation. Bot API send wrappers
# use it to make the invoking user's name a real Telegram mention consistently.
_COMMAND_ACTOR = ContextVar("sam_command_actor", default=None)


def _prefix_command_actor(text, actor):
    if not isinstance(text, str) or actor is None:
        return text
    tag = mention(actor)
    if tag in text:
        return text
    return tag + "\n" + text


def install_command_mention_middleware(application):
    """Add a clickable invoker mention to every text/photo response sent by commands."""
    bot_type = type(application.bot)
    if getattr(bot_type, "_sam_command_mentions_installed", False):
        return

    original_send_message = bot_type.send_message
    async def send_message_with_actor(self, *args, **kwargs):
        actor = _COMMAND_ACTOR.get()
        if actor is not None:
            if "text" in kwargs:
                kwargs["text"] = _prefix_command_actor(kwargs["text"], actor)
            elif len(args) > 1:
                args = (args[0], _prefix_command_actor(args[1], actor), *args[2:])
        return await original_send_message(self, *args, **kwargs)

    original_send_photo = bot_type.send_photo
    async def send_photo_with_actor(self, *args, **kwargs):
        actor = _COMMAND_ACTOR.get()
        if actor is not None and kwargs.get("caption") is not None:
            kwargs["caption"] = _prefix_command_actor(kwargs["caption"], actor)
        return await original_send_photo(self, *args, **kwargs)

    # Patch the bot class rather than one Bot instance; PTB Bot implementations
    # may restrict arbitrary instance attributes.
    bot_type.send_message = send_message_with_actor
    bot_type.send_photo = send_photo_with_actor
    bot_type._sam_command_mentions_installed = True

    # Wrap every registered command, including Sticker Studio commands installed
    # during post_init. The ContextVar is reset even when a handler raises.
    for handlers in application.handlers.values():
        for handler in handlers:
            if not isinstance(handler, CommandHandler):
                continue
            callback = handler.callback
            if getattr(callback, "_sam_command_mention_wrapped", False):
                continue
            async def command_with_actor(update, context, _callback=callback):
                # Designed media/cards own their layout and must not receive a
                # generic invoker line in the caption or image response.
                if getattr(_callback, "_sam_skip_command_mention", False):
                    result = _callback(update, context)
                    return await result if inspect.isawaitable(result) else result
                token = _COMMAND_ACTOR.set(getattr(update, "effective_user", None))
                try:
                    result = _callback(update, context)
                    return await result if inspect.isawaitable(result) else result
                finally:
                    _COMMAND_ACTOR.reset(token)
            command_with_actor._sam_command_mention_wrapped = True
            handler.callback = command_with_actor

def target(update):
    return update.message.reply_to_message.from_user if update.message and update.message.reply_to_message else None

def mentioned_user(update):
    msg=update.effective_message
    if not msg:
        return None
    for entity in (msg.entities or []):
        if entity.type == MessageEntity.TEXT_MENTION and entity.user:
            return entity.user
    return None

def username_from_args(args):
    kind, value, error = parse_target_argument(args)
    return value if kind == "username" and not error else None


def cached_group_user_id(chat_id, username):
    """Find a previously observed username, preferring the current group's cache."""
    with conn() as c:
        return c.execute(
            "SELECT user_id FROM group_usernames WHERE username=? "
            "ORDER BY CASE WHEN chat_id=? THEN 0 ELSE 1 END LIMIT 1",
            (username.lower().lstrip("@"), chat_id),
        ).fetchone()


async def resolve_cached_group_username(update, ctx, username):
    chat = update.effective_chat
    if not chat or not is_group_chat(chat):
        return None, "Username lookup is available only in groups. Reply to the member's message instead."

    row = cached_group_user_id(chat.id, username)
    if not row:
        # Telegram cannot resolve an arbitrary personal @username, but the Bot API
        # can return the current administrator list with real User objects. This
        # makes @username moderation work for admins (including bot admins) even
        # when SAM has never received their messages.
        try:
            administrators = await ctx.bot.get_chat_administrators(chat.id, api_kwargs={"return_bots": True})
            for administrator in administrators:
                admin_user = getattr(administrator, "user", None)
                actual_username = (getattr(admin_user, "username", None) or "").lower()
                if admin_user and actual_username == username.lower().lstrip("@"):
                    return admin_user, None
        except Exception as exc:
            log.debug(
                "Could not resolve @%s from group administrators in chat %s: %s",
                username, chat.id, type(exc).__name__,
            )

        return None, (
            f"@{username} is not in SAM's cache or the group's administrator list. "
            "Telegram does not let bots look up arbitrary personal usernames. "
            "For a regular member, ask them to send a message in this group, then retry, "
            "or reply to one of their messages / provide their numeric Telegram user ID."
        )

    try:
        # get_chat_member returns a proper User object and verifies that the cached
        # account is still present in this group. get_chat(username) is not a valid
        # arbitrary-user lookup in the Telegram Bot API.
        member = await ctx.bot.get_chat_member(chat.id, row["user_id"])
        actual_username = (getattr(member.user, "username", None) or "").lower()
        if actual_username != username.lower().lstrip("@"):
            return None, "That cached username is outdated. Ask the member to send a message in this group, then retry."
        command = (msg.text.split(maxsplit=1)[0].split("@", 1)[0].lstrip("/").lower()
                   if (msg := update.effective_message) and msg.text else "")
        if member.status in {"left", "kicked"} and command != "unban":
            return None, "That account is no longer a member of this group. Reply to a current member's message or use a valid member ID."
        return member.user, None
    except Exception as exc:
        log.warning(
            "Could not verify cached group username @%s in chat %s: %s",
            username, chat.id, type(exc).__name__,
        )
        return None, "That username is cached, but Telegram could not verify the member in this group. Reply to their message or use their Telegram user ID."


async def resolve_moderation_target(update, ctx, args):
    """Resolve reply, clickable mention, cached @username, or numeric ID consistently."""
    msg = update.effective_message
    replied = replied_user(update)
    if replied:
        return replied, None

    mentioned = mentioned_user(update)
    if mentioned:
        return mentioned, None

    for entity in (msg.entities or [] if msg else []):
        if entity.type == MessageEntity.MENTION:
            username = (msg.parse_entity(entity) or "").lstrip("@").lower()
            if username:
                return await resolve_cached_group_username(update, ctx, username)

    kind, value, error = parse_target_argument(args)
    if error == "missing":
        return None, "Reply to a member, use a clickable mention, provide a previously seen @username, or enter a Telegram user ID."
    if error == "invalid":
        return None, "The target is invalid. Provide a valid @username or positive Telegram user ID."

    if kind == "id":
        try:
            return await ctx.bot.get_chat(value), None
        except Exception as exc:
            log.warning("Could not resolve moderation target ID %s: %s", value, type(exc).__name__)
            return None, telegram_error_message(exc, "verify that Telegram user ID")

    if kind == "username":
        return await resolve_cached_group_username(update, ctx, value)

    return None, "The target could not be resolved. Reply to the member's message or provide a valid target."

def forget_group_user(chat_id, user_id):
    """Remove a departed member from every cached group-member lookup."""
    with conn() as c:
        c.execute("DELETE FROM group_members WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        c.execute("DELETE FROM group_usernames WHERE chat_id=? AND user_id=?", (chat_id, user_id))


async def remember_group_user(update, ctx):
    msg=update.effective_message
    user_obj=update.effective_user
    chat=update.effective_chat
    if not msg or not user_obj or not chat or chat.type not in ("group","supergroup") or user_obj.is_bot:
        return
    username=(user_obj.username or "").lower() or None
    try:
        with conn() as c:
            c.execute("""INSERT INTO group_members(chat_id,user_id,display_name,username)
                VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET
                display_name=excluded.display_name,username=excluded.username""",
                (chat.id,user_obj.id,user_obj.first_name or "Member",username))
            c.execute("DELETE FROM group_usernames WHERE chat_id=? AND user_id=?", (chat.id,user_obj.id))
            if username:
                c.execute("""INSERT INTO group_usernames(chat_id,username,user_id,display_name)
                    VALUES(?,?,?,?) ON CONFLICT(chat_id,username) DO UPDATE SET
                    user_id=excluded.user_id,display_name=excluded.display_name""",
                    (chat.id,username,user_obj.id,user_obj.first_name or "Member"))
    except Exception:
        log.exception("Could not cache group username")

def action_mentions(update,ctx):
    user=update.effective_user
    msg=update.effective_message
    if not user or not msg:
        return None,None,None
    me=mention(user)
    if msg.reply_to_message and msg.reply_to_message.from_user:
        return me,mention(msg.reply_to_message.from_user),msg.reply_to_message.message_id
    if msg.entities:
        for ent in msg.entities:
            if ent.type==MessageEntity.TEXT_MENTION and ent.user:
                return me,mention(ent.user),msg.message_id
    if ctx.args: return me,f"<b>{html.escape(' '.join(ctx.args))}</b>",msg.message_id
    return me,None,msg.message_id

PACK_REACTION_EMOJIS = {
    "love":["💛","❤️","🥰"],"hug":["🫂","🤗","🫶"],"kiss":["💛","❤️","🥰"],
    "miss":["🥺","😢"],"care":["🤗","🫶","🥺"],"crush":["😳","🥰"],
    "blush":["😊","☺️","😳"],"shy":["🙈","😊"],"laugh":["😂","🤣","😹"],
    "funny":["🤣","😂","😹"],"wtf":["😱","😳","🤯"],"wow":["😮","😲","🤩"],
    "bruh":["🗿","😐","🙄"],"troll":["😈","🤪"],"aura":["😎","🕶️"],
    "swag":["😎","🕶️"],"dance":["💃","🕺"],"happy":["😊","🥰","😄"],
    "sad":["😔","😢","🥺"],"cry":["😭","😢"],"mad":["😤","😠"],
    "scared":["😨","😱"],"excited":["🤩","🥳","😆"],"welcome":["👋","😊"],
    "bye":["👋","🥺"],"sorry":["🥺","😔"],"slap":["😅","🙈"]
}

async def pack_sticker(bot,kind,cid,reply_id=None):
    global REACTION_PACK
    try:
        if REACTION_PACK is None:
            pack=await bot.get_sticker_set(REACTION_PACK_NAME)
            REACTION_PACK=list(pack.stickers)
        if not REACTION_PACK: return False
        wanted=PACK_REACTION_EMOJIS.get(kind,[])
        matches=[st for st in REACTION_PACK if getattr(st,"emoji",None) in wanted]
        chosen=random.choice(matches or REACTION_PACK)
        await bot.send_sticker(cid,chosen.file_id,reply_to_message_id=reply_id)
        return True
    except Exception:
        log.exception("Reaction sticker pack unavailable")
        return False

async def sticker(bot,kind,cid,reply_id=None):
    try:
        with conn() as c: rows=c.execute("SELECT file_id FROM custom_stickers WHERE action_name=?",(kind,)).fetchall()
        if rows:
            await bot.send_sticker(cid,random.choice([r["file_id"] for r in rows]),reply_to_message_id=reply_id)
            return True
        await pack_sticker(bot,kind,cid,reply_id)
        return True
    except Exception:
        log.exception("Reaction sticker send failed")
        return False

def detect_mood(text):
    t=(text or "").lower()
    rules=[
        ("laugh",r"\b(lol|lmao|haha+|hehe+|rofl|funny|joke|😂|🤣)\b|😂|🤣"),
        ("wow",r"\b(wow|omg|seriously|really|shocked|surprise|unbelievable)\b|😱|😳|🤯"),
        ("sad",r"\b(sad|udaas|dukhi|upset|unhappy|lonely|miss you|bura lag|cry|rona)\b|😔|😢|🥺|😭"),
        ("care",r"\b(thank you|thanks|shukriya|proud of you|well done|good job|you helped)\b|🫶|🤗"),
        ("excited",r"\b(excited|can't wait|cant wait|lets go|let's go|finally|congratulations|congrats|yaaay)\b|🔥|🥳|🤩"),
        ("happy",r"\b(happy|khush|great|awesome|amazing|nice|good news|cute|lovely|perfect|beautiful)\b|😊|😁|🥰")
    ]
    for kind,pattern in rules:
        if re.search(pattern,t,re.I): return kind
    return None

AUTO_REACTION_EMOJI = {
    "laugh":"😂", "wow":"🤯", "sad":"😔", "care":"🫶",
    "excited":"🔥", "happy":"❤️"
}

async def auto_reaction(bot,kind,cid,reply_id):
    emoji=AUTO_REACTION_EMOJI.get(kind)
    if not emoji: return
    now=time.time()
    if now-LAST_AUTO_REACTION.get(cid,0)<4: return
    LAST_AUTO_REACTION[cid]=now
    try:
        await bot.set_message_reaction(
            chat_id=cid, message_id=reply_id,
            reaction=[ReactionTypeEmoji(emoji=emoji)]
        )
    except Exception:
        log.debug("Telegram emoji reaction unavailable for chat %s",cid,exc_info=True)

async def conversation_sticker(bot,kind,cid,reply_id):
    """Send an occasional, non-intimate expressive sticker chosen by Sam's chat model."""
    allowed={"laugh","happy","wow","sad","excited","shy","wtf","care"}
    if kind not in allowed:
        return False
    now=time.time()
    if now-LAST_AUTO_STICKER.get(cid,0)<15:
        return False
    LAST_AUTO_STICKER[cid]=now
    try:
        return bool(await sticker(bot,kind,cid,reply_id))
    except Exception:
        log.exception("Conversation sticker failed for mood %s",kind)
        return False

async def add_sticker(update,ctx):
    if update.effective_user.id not in OWNER_IDS: return await update.message.reply_text(small_caps_html("⛔ Owner only."))
    cmd=update.message.text.split()[0].lstrip("/").split("@")[0].lower(); reply=update.message.reply_to_message
    if not reply or not reply.sticker: return await update.message.reply_text(small_caps_html(f"Reply to a sticker and use /{cmd}."))
    st=reply.sticker
    with conn() as c: c.execute("INSERT INTO custom_stickers(action_name,file_id,unique_id) VALUES(?,?,?) ON CONFLICT(file_id) DO NOTHING",(cmd[3:],st.file_id,st.file_unique_id))
    await update.message.reply_text(small_caps_html(f"✅ The sticker was saved for /{cmd[3:]}."))

async def remove_sticker(update,ctx):
    if update.effective_user.id not in OWNER_IDS: return await update.message.reply_text(small_caps_html("⛔ Owner only."))
    cmd=update.message.text.split()[0].lstrip("/").split("@")[0].lower(); action=cmd[6:]
    with conn() as c:
        if ctx.args and ctx.args[0].lower()=="all": n=c.execute("DELETE FROM custom_stickers WHERE action_name=?",(action,)).rowcount
        elif update.message.reply_to_message and update.message.reply_to_message.sticker:
            st=update.message.reply_to_message.sticker
            n=c.execute("DELETE FROM custom_stickers WHERE action_name=? AND (file_id=? OR unique_id=?)",(action,st.file_id,st.file_unique_id)).rowcount
        else: return await update.message.reply_text(small_caps_html(f"Reply to a sticker or use /{cmd} all."))
    await update.message.reply_text(small_caps_html(f"🗑️ /{action} se {n} sticker remove hue."))

def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 ᴀɪ & ʙᴀsɪᴄ",callback_data="menu_ai",style="primary"),
         InlineKeyboardButton("💞 sᴏᴄɪᴀʟ ᴀᴄᴛɪᴏɴs",callback_data="menu_social",style="success")],
        [InlineKeyboardButton("🎨 sᴛɪᴄᴋᴇʀ sᴛᴜᴅɪᴏ",callback_data="menu_stickers",style="primary"),
         InlineKeyboardButton("👥 ғʀɪᴇɴᴅs & ᴛᴀɢs",callback_data="menu_friends",style="success")],
        [InlineKeyboardButton("👤 ᴘʀᴏғɪʟᴇ & ᴘʀᴏɢʀᴇss",callback_data="menu_profile",style="primary"),
         InlineKeyboardButton("💰 ᴇᴄᴏɴᴏᴍʏ",callback_data="menu_economy",style="success")],
        [InlineKeyboardButton("🧩 ɢᴀᴍᴇs & ᴘᴜᴢᴢʟᴇs",callback_data="menu_games",style="primary"),
         InlineKeyboardButton("🛡️ ɢʀᴏᴜᴘ ᴀᴅᴍɪɴ",callback_data="menu_admin",style="success")],
        [InlineKeyboardButton("📚 ᴀʟʟ ᴄᴏᴍᴍᴀɴᴅs",callback_data="menu_all",style="primary"),
         InlineKeyboardButton("❔ ǫᴜɪᴄᴋ ɢᴜɪᴅᴇ",callback_data="menu_how",style="success")],
        [InlineKeyboardButton("sᴜᴘᴘᴏʀᴛ",url="https://t.me/Aadixbots",style="primary"),
         InlineKeyboardButton("ᴅᴇᴠᴇʟᴏᴘᴇʀ",url="https://t.me/Chocopie_paglu",style="success")]
    ])

MENU_PAGES = {
    "menu_ai": (
        "🤖 <b>AI & BASIC COMMANDS</b>\n\n"
        "/start or /menu — Open the welcome screen and feature menu.\n"
        "/help — Open the complete command guide.\n"
        "/about or /info — Read what Sam can do.\n"
        "/ping — Check whether the bot is responding.\n"
        "/developer — Show the developer contact.\n"
        "/google query — Create a Google search link for your query.\n"
        "/d — Delete the message you replied to (where permissions allow).\n"
        "/myid — Show your ID; reply to someone to see theirs. /broadcast, /say, /banall — Owner-only.\n"
        "/broadcast text · /say text · /banall — Owner-only controls.\n\n"
        "<b>Chat:</b> In private chat, send a normal message. In groups, mention Sam or reply to one of Sam's messages."
    ),
    "menu_social": (
        "💞 <b>SOCIAL ACTIONS</b>\n\n"
        "Send a playful reaction command. Reply to a member's message to target that person; without a reply, the action is sent as a general reaction.\n\n"
        + " · ".join("/" + x for x in ACTIONS) +
        "\n\n<b>Custom action stickers:</b>\n"
        "Use /addNAME while replying to a sticker to add it to that action. Use /removeNAME while replying to a sticker to remove it. Example: /addhug or /removehug. Use /removeNAME all only if you intend to clear that action's saved stickers."
    ),
    "menu_stickers": (
        "🎨 <b>STICKER STUDIO</b>\n\n"
        "/q text — Create a text quote sticker.\n"
        "/q pink text — Choose a colour style.\n"
        "/q r — Quote the message you replied to, including its sender.\n"
        "/q r pink — Quote a replied message with a colour style.\n"
        "/sticker — Reply to a photo and convert it to a static sticker.\n"
        "/own — Reply to a sticker to manually save it to your personal pack.\n"
        "/pack — Get your personal sticker-pack link.\n"

        "/stickerhelp — Open sticker examples and usage tips.\n\n"
        "<blockquote>Tip: /q creates a preview only. It does not automatically save the sticker. Use /own when you want to save a sticker.</blockquote>"
    ),
    "menu_friends": (
        "👥 <b>FRIENDS & TAGS</b>\n\n"
        "/addf tag — Save the replied-to member under a tag.\n"
        "/tag tag or /t tag — Mention friends saved under that tag.\n"
        "Reply to the member and use /ctag new_tag — Rename their saved tag.\n"
        "/delf tag — Remove a saved friend entry.\n"
        "/allf — List your saved friends and tags.\n"
        "/friend — Count your saved friends.\n"
        "/friends — Show detailed friend-system help.\n"
        "/setemoji — Reply to a friend and include a Telegram Premium custom emoji to save it with their tag.\n\n"
        "<blockquote>Reply to the member's message when a command asks you to save or manage a person. Use /friends for exact argument examples.</blockquote>"
    ),
    "menu_profile": (
        "👤 <b>PROFILE & PROGRESS</b>\n\n"
        "/profile — Show your coins, level, XP, streak and game stats.\n"
        "/bal — Check your current coin balance.\n"
        "/level — View your current level and XP progress.\n"
        "/xp — View your experience points.\n"
        "/rank — Show your personal rank.\n"
        "/streak — Check your daily activity streak.\n"
        "/leaderboard — View the activity leaderboard.\n"
        "/top — View the coin leaderboard.\n\n"
        "<blockquote>Activity and rewards are tracked by the bot. Progress can vary by group and feature.</blockquote>"
    ),
    "menu_economy": (
        "💰 <b>VIRTUAL COINS</b>\n\n"
        "/daily — Claim the daily coin reward (cooldown applies).\n"
        "/work — Earn coins from a work task (cooldown applies).\n"
        "/bal — Check your balance.\n"
        "/give amount — Reply to a member and transfer the chosen amount.\n"
        "/top — See the coin leaderboard.\n"
        "/rob — Run the bot's fictional coin challenge against a replied-to member.\n"
        "/protect — Check or activate the in-game protection mechanic.\n\n"
        "<blockquote>Coins are in-bot points only. They have no cash value and cannot be withdrawn or purchased here.</blockquote>"
    ),
    "menu_games": (
        "🧩 <b>GAMES & PUZZLES</b>\n\n"
        "/scramble · /guess · /wordchain — Play quick chat games. /stopgame — End the active round.\n"
        "/puzzle — Get a puzzle and answer in the chat.\n"
        "/tictactoe — Reply to another member to start Tic-Tac-Toe.\n"
        "/couples — Create a match card from two active group members and available profile photos.\n"
        "The compatibility score is random and just for fun. At least two members must have chatted in the group since tracking began.\n"
        "/g number — Submit a guess in the active number event.\n"
        "/truth [en|hi] — Get a conversation question.\n"
        "/dare [en|hi] — Get a safe, chat-only prompt.\n"
        "/tr [en|hi] — Reply to a message to translate it (default: Hinglish).\n"
        "/game — Show the quick group-game prompt.\n"
        "/join — Currently inactive; no joinable game session is running.\n"
        "/endgame — Admins clear active in-memory group games, including Tic-Tac-Toe.\n"
        "/kill and /revive — Fictional in-bot elimination game; no real-world effect."
    ),
    "menu_admin": (
        "🛡️ <b>GROUP ADMIN & UTILITIES</b>\n\n"
        "<b>Member moderation</b>\n"
        "/kick · /ban · /unban — Remove, ban or unban a member.\n"
        "/mute [minutes] · /unmute — Restrict or restore a member's messages.\n"
        "/warn · /warnings · /resetwarns — Manage a member's warning count.\n"
        "/promote · /demote — Change a member's admin permissions.\n\n"
        "<b>Messages & rules</b>\n"
        "/pin · /unpin — Manage pinned messages.\n"
        "/purge — Reply to the earliest message to remove a recent range (up to 100).\n"
        "/rules · /setrules text — View or update group rules; use /setrules with no text to clear.\n"
        "/lock links · /unlock links — Delete member links while allowing admin links.\n"
        "/setwelcome text · /delsetwelcome — Configure or clear the custom welcome text; {name} inserts the member name.\n\n"
        "<b>Filters & join requests</b>\n"
        "/filters word response · /delfilters word · /filterlist — Manage keyword replies.\n"
        "/addblacklist phrase · /removeblock phrase · /blocklist — Manage blocked phrases.\n"
        "/approve user_id · /unapprove user_id — Approve or decline a join request.\n"
        "/admin · /admins — List group administrators. /report — Reply to a member to privately report them to admins.\n"
        "/groupinfo — Show group name, chat ID, member count and admin count.\n"
        "/afk [reason] · /back — Set or clear your away status.\n"
        "/save name text · /get name · /notes — Save, read and list group notes (saving is admin-only).\n\n"
        "<blockquote>Most moderation/configuration commands require group-admin rights. Sam also needs the relevant Telegram permissions. Reply to a member or use @username / user ID where supported.</blockquote>"
    ),
    "menu_all": (
        "📚 <b>COMMAND DIRECTORY</b>\n\n"
        "<b>Core:</b> /start · /menu · /help · /about · /info · /developer · /ping · /commands · /google · /d · /myid\n"
        "<b>Community:</b> /afk · /back · /save · /get · /notes · /groupinfo\n"
        "<b>Profile:</b> /profile · /bal · /level · /xp · /rank · /streak · /leaderboard · /top\n"
        "<b>Economy:</b> /daily · /work · /give · /rob · /protect\n"
        "<b>Games:</b> /g · /scramble · /guess · /wordchain · /stopgame · /couples · /puzzle · /tictactoe · /kill · /revive · /truth · /dare · /game · /join · /endgame\n"
        "<b>Friends:</b> /addf · /tag · /t · /ctag · /delf · /allf · /friend · /friends · /setemoji\n"
        "<b>Group tools:</b> /groupinfo · /admin · /admins · /report · /kick · /ban · /unban · /mute · /unmute · /warn · /warnings · /resetwarns · /promote · /demote · /pin · /unpin · /purge · /rules · /setrules · /filters · /delfilters · /filterlist · /addblacklist · /removeblock · /blocklist · /approve · /unapprove · /setwelcome · /delsetwelcome · /lock links · /unlock links\n"
        "<b>Stickers:</b> /q · /sticker · /own · /pack · /stickerhelp\n"
        "<b>Media:</b> /waifu · /url\n"
        "<b>Translation:</b> /tr [language] — Reply to a message for Hinglish or another language.\n"
        "<b>Owner-only:</b> /broadcast · /say · /banall\n"
        "<b>Social:</b> " + " · ".join("/" + x for x in ACTIONS) +
        "\n\nUse the category buttons for explanations and examples. Commands may be limited by chat type, permissions or reply context."
    ),
    "menu_how": (
        "❔ <b>QUICK USAGE GUIDE</b>\n\n"
        "1. Open /start to see the category menu.\n"
        "2. Tap a category to read what each command does.\n"
        "3. For reply-based commands, reply to the target member's message first.\n"
        "4. For commands with arguments, type the value after the command (example: /give 25 while replying to a member).\n"
        "5. If a moderation command fails, check both your admin role and Sam's required group permissions.\n\n"
        "Use /help for the text command guide and /stickerhelp for sticker-specific examples."
    )
}

def build_start_welcome_text(stats, telegram_user):
    """Build /start copy with the member name linked to their Telegram profile."""
    return small_caps_html(
        "🌷 <b>SAM | AI COMPANION</b>\n\n"
        f"ʜᴇʏ, {mention(telegram_user)}. ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ sᴀᴍ.\n"
        f"━━━━━━━━━━━━━━━━━━\n💰 <b>{stats['coins']}</b> ᴄᴏɪɴs  ·  ⭐ <b>ʟᴇᴠᴇʟ {stats['level']}</b>  ·  🔥 <b>{stats['streak']}</b>-ᴅᴀʏ sᴛʀᴇᴀᴋ\n\n"
        "<blockquote>ᴄʜᴀᴛ ᴡɪᴛʜ sᴀᴍ ᴅɪʀᴇᴄᴛʟʏ, ᴏʀ ᴄʜᴏᴏsᴇ ᴀ sᴇᴄᴛɪᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴛʜᴇ ғᴇᴀᴛᴜʀᴇs.</blockquote>\n"
        "<i>ᴛᴀᴘ ᴀ ᴄᴀᴛᴇɢᴏʀʏ ᴛᴏ ᴏᴘᴇɴ ɪᴛs ᴄᴏᴍᴍᴀɴᴅ ɢᴜɪᴅᴇ.</i>"
    )


async def start(update,ctx):
    try:
        await ctx.bot.set_message_reaction(
            chat_id=update.effective_chat.id,
            message_id=update.effective_message.message_id,
            reaction=[ReactionTypeEmoji(emoji="❤️")],
        )
    except Exception:
        log.debug("Could not add heart reaction to /start message",exc_info=True)
    r=touch(update.effective_user)
    await ctx.bot.send_message(
        chat_id=update.effective_chat.id,
        text=build_start_welcome_text(r, update.effective_user),
        parse_mode=ParseMode.HTML,
        reply_markup=menu(),
    )
async def buttons(update,ctx):
    q=update.callback_query
    await q.answer()
    d=q.data
    if d=="back":
        return await q.edit_message_text(
            small_caps_html("🌷 <b>SAM | MAIN MENU</b>\nChoose a category to explore:"),
            parse_mode=ParseMode.HTML,
            reply_markup=menu()
        )
    page=MENU_PAGES.get(d)
    if not page:
        return
    await q.edit_message_text(
        small_caps_html(page),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⬅️ ʙᴀᴄᴋ ᴛᴏ ᴍᴇɴᴜ",callback_data="back",style="primary")]
        ]),
        disable_web_page_preview=True
    )

async def sticker_help(update, ctx):
    message = (
        "🎨 <b>STICKER STUDIO GUIDE</b>\n\n"
        "/q your text — Create a text quote sticker.\n"
        "/q pink your text — Apply a colour preset.\n"
        "Reply to a message with /q r — Create a quote using that sender and message.\n"
        "Reply with /q r pink — Use the same quote layout with a colour preset.\n"
        "Reply to a photo with /sticker — Convert it to a static sticker.\n"
        "Reply to a sticker with /own — Manually save it to your personal pack.\n"
        "/pack — Get the link to your personal pack.\n\n"
        "<blockquote>Quote previews are not saved automatically. Use /own only when you want to save a sticker. Personal packs currently support static stickers.</blockquote>"
    )
    await update.effective_message.reply_text(message, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def help_cmd(update, ctx):
    touch(update.effective_user)
    message = (
        "🔷 <b>SAM — QUICK COMMAND GUIDE</b>\n\n"
        "<b>🤖 Basics</b>\n"
        "/start — Open the button menu. /help or /commands — Command guide.\n"
        "/about or /info — About Sam. /ping — Check response. /developer — Contact the developer.\n"
        "/google words — Make a Google search link. /d — Admin-only: delete a replied message (Sam needs Delete Messages permission).\n"
        "/myid — Show your Telegram ID; reply to someone to see theirs.\n"
        "/broadcast text · /say text · /banall — Owner-only controls.\n\n"
        "<b>👤 Profile</b>\n"
        "/profile — Your full stats. /bal — Your coins. /level or /xp — Level progress.\n"
        "/rank — Your coin rank. /streak — Daily activity. /leaderboard — Top levels/XP. /top — Top coins.\n\n"
        "<b>💰 Economy</b>\n"
        "/daily — Claim a daily reward. /work — Earn coins.\n"
        "/give 100 — Reply to transfer coins. /rob — Fictional in-bot coin challenge. /protect 1, 24 or 48 — Game protection (400 coins).\n\n"
        "<b>🎮 Games</b>\n"
        "/scramble — Unscramble a word. /guess — Guess 1–100. /wordchain — Continue the English word chain. /stopgame — Stop the active game.\n"
        "/g 456 — Guess in the active group event. /couples — Generate a match card for two group members. /puzzle — Get a puzzle.\n"
        "/tictactoe — Reply to a member to start. /truth en or /dare hi — Safe prompts. Reply to a message with /tr for Hinglish translation.\n"
        "/game — Show a quick prompt. /join — Currently inactive; no joinable game session is implemented. /endgame — Admins clear active in-memory group games. /kill and /revive — Fictional in-bot elimination game; no real-world effect.\n\n"
        "<b>👥 Friends</b>\n"
        "/addf tag — Reply to save a friend. /tag tag or /t tag — Mention saved friends.\n"
        "Reply to the member and use /ctag new_tag — Rename their tag. /delf tag — Remove. /allf — List. /friend — Count. /friends — Full instructions. /setemoji — Reply to a friend and include a Telegram Premium custom emoji.\n\n"
        "<b>🛡️ Group tools</b>\n"
        "/groupinfo — Group details. /admin or /admins — List admins. /report — Reply to a member to privately report them to admins. /afk [reason] — Mark yourself away. /back — Clear AFK status. /save name text — Admins save a group note. /get name — Read it. /notes — List notes.\n"
        "/kick, /ban, /unban, /mute, /unmute — Moderate members. /warn, /warnings, /resetwarns — Manage warnings.\n"
        "/promote, /demote — Change admin status. /pin, /unpin, /purge — Manage messages.\n"
        "/rules, /setrules text — Group rules; bare /setrules clears them. /setwelcome text, /delsetwelcome — Welcome text; {name} inserts the member name. /lock links, /unlock links — Link filter.\n"
        "/filters word reply, /delfilters word, /filterlist — Keyword replies.\n"
        "/addblacklist phrase, /removeblock phrase, /blocklist — Blocked phrases. /approve or /unapprove ID — Join requests.\n\n"
        "<b>🎨 Stickers & media</b>\n"
        "/q text — Text sticker. /q pink text — Colour style. Reply + /q r — Quote a message. Add pink with /q r pink.\n"
        "/sticker — Reply to a photo to convert it. /own — Manually save a replied sticker. /pack — Your pack link. /stickerhelp — Examples.\n"
        "/waifu — Identify a fictional character in an image. /url — Get a replied image's direct URL.\n\n"
        "<b>💞 Social</b>\n"
        + " · ".join("/" + name for name in ACTIONS) +
        "\nReply to a member to target social actions. /addNAME and /removeNAME manage action stickers.\n\n"
        "<i>Reply-based commands need a replied message. Admin tools need the right Telegram permissions. Open /start and tap a category for details.</i>"
    )
    await update.effective_message.reply_text(message, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

async def about(update,ctx):
    await update.message.reply_text(small_caps_html(
        "🔷 <b>ABOUT SAM</b>\n\n"
        "Sam is an AI-powered Telegram companion featuring natural chat, social actions, custom stickers, friend tags, virtual coins, progress tracking, games, puzzles and group utilities.\n\n"
        "<blockquote>Tip: Open /start to explore the feature menu, or use /help for the command list.</blockquote>"),
        parse_mode="HTML")

async def myid(update, ctx):
    msg = update.effective_message
    actor = update.effective_user
    if not msg or not actor:
        return
    lines = [f"👤 <b>Your ID:</b> <code>{actor.id}</code>"]
    replied = replied_user(update)
    if replied and replied.id != actor.id:
        lines.append(f"👥 <b>Replied user:</b> {html.escape(replied.full_name or 'Member')} · <code>{replied.id}</code>")
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        lines.append(f"💬 <b>Chat ID:</b> <code>{chat.id}</code>")
    await msg.reply_text(small_caps_html("\n".join(lines)), parse_mode=ParseMode.HTML)


def professional_report(title, sections, footer=None):
    """Build a consistent, readable HTML report for Telegram command responses."""
    lines = [f"📊 <b>{html.escape(str(title))}</b>", "━━━━━━━━━━━━━━━━━━"]
    for heading, rows in sections:
        lines.append(f"\n<b>{html.escape(str(heading))}</b>")
        for label, value in rows:
            lines.append(f"├ <b>{html.escape(str(label))}:</b> {html.escape(str(value))}")
    if footer:
        lines.extend(["", "━━━━━━━━━━━━━━━━━━", f"<i>{html.escape(str(footer))}</i>"])
    return "\n".join(lines)


async def groupinfo(update, ctx):
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or chat.type not in ("group", "supergroup"):
        if msg:
            await msg.reply_text(small_caps_html("Use /groupinfo inside a group."))
        return

    details = chat
    member_count = None
    admins = []
    admin_error = False
    bot_member = None
    try:
        details = await ctx.bot.get_chat(chat.id)
    except Exception:
        log.warning("Could not retrieve chat details for %s", chat.id, exc_info=True)
    try:
        member_count = await ctx.bot.get_chat_member_count(chat.id)
    except Exception:
        log.warning("Could not retrieve member count for %s", chat.id, exc_info=True)
    try:
        admins = await ctx.bot.get_chat_administrators(chat.id)
    except Exception:
        admin_error = True
        log.warning("Could not retrieve administrators for %s", chat.id, exc_info=True)
    try:
        me = await ctx.bot.get_me()
        bot_member = await ctx.bot.get_chat_member(chat.id, me.id)
    except Exception:
        log.warning("Could not retrieve Sam's permissions in chat %s", chat.id, exc_info=True)

    admin_count = "Unavailable" if admin_error else str(len(admins))
    bot_admin_count = "Unavailable" if admin_error else str(sum(1 for item in admins if getattr(item.user, "is_bot", False)))
    username = getattr(details, "username", None)
    slow_seconds = int(getattr(details, "slow_mode_delay", 0) or 0)
    linked_chat_id = getattr(details, "linked_chat_id", None)
    forum_enabled = bool(getattr(details, "is_forum", False))
    content_protected = bool(getattr(details, "has_protected_content", False))

    rights = getattr(bot_member, "privileges", None) or bot_member
    permission_map = [
        ("Manage chat", "can_manage_chat"),
        ("Delete messages", "can_delete_messages"),
        ("Invite users", "can_invite_users"),
        ("Pin messages", "can_pin_messages"),
        ("Manage voice chats", "can_manage_video_chats"),
        ("Restrict members", "can_restrict_members"),
        ("Promote members", "can_promote_members"),
        ("Change group info", "can_change_info"),
    ]
    if bot_member and getattr(bot_member, "status", None) not in ("administrator", "creator"):
        permission_rows = [("Administrator", "No")]
    elif rights:
        permission_rows = [(label, "Yes" if bool(getattr(rights, field, False)) else "No") for label, field in permission_map]
    else:
        permission_rows = [("Permissions", "Unavailable")]

    sections = [
        ("Chat identity", [
            ("Title", getattr(details, "title", None) or chat.title or "Group"),
            ("Chat ID", chat.id),
            ("Username", f"@{username}" if username else "Private"),
            ("Chat type", str(getattr(details, "type", chat.type)).replace("_", " ").title()),
        ]),
        ("Membership", [
            ("Total members", member_count if member_count is not None else "Unavailable"),
            ("Administrators", admin_count),
            ("Bot administrators", bot_admin_count),
            ("VIP / custom roles", "Not available through Telegram Bot API"),
            ("Deleted accounts", "Not available through Telegram Bot API"),
        ]),
        ("Group configuration", [
            ("Forum topics", "Enabled" if forum_enabled else "Disabled"),
            ("Slow mode", f"{slow_seconds} seconds" if slow_seconds else "Disabled"),
            ("Linked channel", linked_chat_id if linked_chat_id else "Not connected"),
            ("Content protection", "Enabled" if content_protected else "Disabled"),
        ]),
        ("Sam administrator permissions", permission_rows),
    ]
    report = professional_report(
        "CHAT INTELLIGENCE REPORT",
        sections,
        "Values are retrieved from Telegram; unavailable fields are not estimated.",
    )
    await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML, disable_web_page_preview=True)


def remember_active_group(chat):
    if chat and chat.type in ("group", "supergroup"):
        with conn() as c:
            c.execute("INSERT INTO active_groups(chat_id,title,added_at) VALUES(?,?,?) ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title",
                      (chat.id, chat.title or "", time.time()))

async def afk(update, ctx):
    msg = update.effective_message
    chat = update.effective_chat
    actor = update.effective_user
    if not msg or not chat or chat.type not in ("group", "supergroup") or not actor:
        if msg:
            await msg.reply_text(small_caps_html("Use /afk inside a group."))
        return
    reason = " ".join(ctx.args or []).strip()[:160]
    with conn() as c:
        c.execute(
            "INSERT INTO afk_status(chat_id,user_id,reason,started_at,last_notice_at) VALUES(?,?,?,?,0) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET reason=excluded.reason,started_at=excluded.started_at,last_notice_at=0",
            (chat.id, actor.id, reason, time.time()),
        )
    suffix = f"\nReason: {html.escape(reason)}" if reason else ""
    await msg.reply_text(small_caps_html(f"🌙 {mention(actor)} is now marked AFK.{suffix}"), parse_mode=ParseMode.HTML)


async def back(update, ctx):
    msg = update.effective_message
    chat = update.effective_chat
    actor = update.effective_user
    if not msg or not chat or chat.type not in ("group", "supergroup") or not actor:
        if msg:
            await msg.reply_text(small_caps_html("Use /back inside a group."))
        return
    with conn() as c:
        cur = c.execute("DELETE FROM afk_status WHERE chat_id=? AND user_id=?", (chat.id, actor.id))
        removed = cur.rowcount > 0
    await msg.reply_text(small_caps_html("👋 Welcome back! Your AFK status is cleared." if removed else "You were not marked AFK."))



# Chat games live in group_settings so Vercel cold starts do not erase active rounds.
SCRAMBLE_WORDS = ("planet", "orange", "puzzle", "garden", "silver", "window", "monkey", "castle", "rocket", "butter", "kitten", "bridge")
WORDCHAIN_WORDS = set("""
apple ant aunt able about above actor adapt after again agent agree ahead alarm album alert alien alive allow alone along angel anger angle angry animal answer anyone april arena argue arise armed army arrow artist aside audio avoid awake award aware awful
baby back bake ball band bank base bath beach begin below bench berry birth black blame blank blind block blood board brain bread break brick bride brief bring broad brown brush build bunch buyer cabin cable camel candy carry catch cause chain chair chalk charm chart chase cheap check chest chief child choose chord civil claim class clean clear climb clock close cloud coach coast color comic coral couch count court cover craft crash crazy cream crime cross crowd crown dance daily dairy doubt draft drama dream dress drink drive earth eight elbow empty enemy enjoy enter equal error event every exact exist extra faith false family fancy fault field final first flame flash floor focus force frame fresh front fruit funny giant given glass globe glory grace grade grain grand grass green greet group guard guess guest guide habit happy heart heavy hello horse hotel house human humor ideal image index inner input issue ivory jelly joint judge juice knife knock known label labor large later laugh layer learn leave legal lemon level light limit local logic lucky lunch magic major maker mango march match maybe medal media mercy metal might minor model money month moral motor mouse mouth music never night noise north novel nurse ocean offer often olive onion orbit order other owner paint panel paper party peace peach pearl phase phone photo piano piece pilot pink place plane plant plate point power press price pride prime print prize proof proud queen quick quiet radio raise range rapid reach ready reply right river roast round royal ruler rural scale scene scope score sense serve shade shake share sharp sheep sheet shelf shell shift shine shirt shock short sight skill sleep slice smile smoke solid sound south space speak speed spice spine sport stack stage stand state steam steel stick still stone storm story study sugar sweet table teach thank theme there thick thing think third those three throw tiger tight title today token tooth topic total touch tower train treat trend trial trust truth uncle under unity until upper upset urban usage usual value video visit voice waste watch water wheel where which while white whole woman world worry write wrong zebra zero
""".split())

async def chat_game_command(update, ctx):
    msg, chat, actor = update.effective_message, update.effective_chat, update.effective_user
    if not msg or not chat or not actor:
        return
    command = msg.text.split()[0].split("@")[0].lstrip("/").lower()
    if chat.type not in ("group", "supergroup", "private"):
        return await msg.reply_text("These games work in private chats and groups.")
    if command == "stopgame":
        raw = group_state(chat.id, "chat_game")
        if not raw:
            return await msg.reply_text("There is no active chat game.")
        try:
            game = json.loads(raw)
        except (TypeError, ValueError):
            game = {}
        group_state(chat.id, "chat_game", "", True)
        answer = game.get("word") if game.get("type") == "scramble" else game.get("secret") if game.get("type") == "guess" else game.get("last_word")
        return await msg.reply_text(f"Game stopped. Answer: {answer or 'round ended'}.")
    existing = group_state(chat.id, "chat_game")
    if existing:
        try:
            active = json.loads(existing)
        except (TypeError, ValueError):
            active = {}
        if active:
            return await msg.reply_text("Ek chat mein ek hi game chal sakta hai. Pehle /stopgame karo.")
    if command == "scramble":
        word = random.choice(SCRAMBLE_WORDS)
        letters = list(word)
        random.shuffle(letters)
        if "".join(letters) == word:
            letters.reverse()
        game = {"type": "scramble", "word": word, "scrambled": "".join(letters)}
        group_state(chat.id, "chat_game", json.dumps(game), True)
        return await msg.reply_text(f"🐈‍⬛ Unscramble this word: <b>{game['scrambled'].upper()}</b>\nFirst correct answer wins 30 coins in groups.", parse_mode="HTML")
    if command == "guess":
        secret = random.randint(1, 100)
        group_state(chat.id, "chat_game", json.dumps({"type": "guess", "secret": secret}), True)
        return await msg.reply_text("☘️ I picked a number from 1 to 100. Send guesses in the chat. Correct answer wins 30 coins in groups.")
    if command == "wordchain":
        first = random.choice(("tiger", "apple", "river", "house", "train", "cloud"))
        group_state(chat.id, "chat_game", json.dumps({"type": "wordchain", "last_word": first, "last_user": None, "used": [first]}), True)
        return await msg.reply_text(f"📞 Word chain started. First word: <b>{first}</b>\nSend an English word starting with <b>{first[-1].upper()}</b> (3+ letters). 5 coins per valid word in groups.", parse_mode="HTML")

async def _award_chat_game_coins(chat, actor, amount):
    if chat.type not in ("group", "supergroup"):
        return
    touch(actor)
    with conn() as db:
        db.execute("UPDATE users SET coins=coins+? WHERE id=?", (amount, actor.id))

async def chat_game_text(update, ctx):
    msg, chat, actor = update.effective_message, update.effective_chat, update.effective_user
    if not msg or not msg.text or not chat or not actor or msg.text.startswith("/"):
        return
    raw = group_state(chat.id, "chat_game")
    if not raw:
        return
    try:
        game = json.loads(raw)
    except (TypeError, ValueError):
        group_state(chat.id, "chat_game", "", True)
        return
    kind = game.get("type")
    text_value = msg.text.strip().lower()
    if kind == "scramble":
        if text_value != game.get("word"):
            return
        group_state(chat.id, "chat_game", "", True)
        await _award_chat_game_coins(chat, actor, 30)
        suffix = " +30 coins" if chat.type in ("group", "supergroup") else ""
        await msg.reply_text(f"🎉 Correct. {html.escape(actor.first_name or 'Player')} won{suffix}. Answer: <b>{html.escape(game['word'])}</b>", parse_mode="HTML")
        raise ApplicationHandlerStop
    if kind == "guess":
        if not re.fullmatch(r"\d{1,3}", text_value):
            return
        guess = int(text_value)
        if not 1 <= guess <= 100:
            await msg.reply_text("Choose a whole number from 1 to 100.")
        elif guess == int(game["secret"]):
            group_state(chat.id, "chat_game", "", True)
            await _award_chat_game_coins(chat, actor, 30)
            suffix = " +30 coins" if chat.type in ("group", "supergroup") else ""
            await msg.reply_text(f"🎉 Correct number. {html.escape(actor.first_name or 'Player')} won{suffix}.")
        else:
            await msg.reply_text("Higher ⬆️" if guess < int(game["secret"]) else "Lower ⬇️")
        raise ApplicationHandlerStop
    if kind == "wordchain":
        word = text_value.strip(".,!?;:")
        if not re.fullmatch(r"[a-z]{3,24}", word):
            return
        if actor.id == game.get("last_user"):
            await msg.reply_text("Ek turn mein ek hi word. Kisi aur ko pehle chance do.")
        elif word[0] != str(game.get("last_word", ""))[-1:]:
            await msg.reply_text(f"Word must start with <b>{html.escape(str(game.get('last_word','')[-1:]).upper())}</b>.", parse_mode="HTML")
        elif word in game.get("used", []) or word not in WORDCHAIN_WORDS:
            await msg.reply_text("That word is repeated or not in my basic English word list. Try another valid word.")
        else:
            game["last_word"], game["last_user"] = word, actor.id
            game.setdefault("used", []).append(word)
            game["used"] = game["used"][-100:]
            group_state(chat.id, "chat_game", json.dumps(game), True)
            await _award_chat_game_coins(chat, actor, 5)
            suffix = " +5 coins" if chat.type in ("group", "supergroup") else ""
            await msg.reply_text(f"✅ {html.escape(word)} accepted{suffix}. Next word starts with <b>{word[-1].upper()}</b>.", parse_mode="HTML")
        raise ApplicationHandlerStop

async def number_guess(update, ctx):
    msg = update.effective_message
    chat = update.effective_chat
    player = update.effective_user
    if not msg or not chat or chat.type not in ("group", "supergroup"):
        if msg:
            await msg.reply_text(small_caps_html("This game is available in groups only."))
        return
    if not player:
        return await msg.reply_text(small_caps_html("A Telegram user account is required to play."))

    remember_active_group(chat)
    args = list(ctx.args or [])

    if not args:
        with conn() as c:
            game = c.execute("SELECT * FROM number_games WHERE chat_id=?", (chat.id,)).fetchone()
        if not game:
            report = professional_report(
                "NUMBER CHALLENGE",
                [("Round status", [("Status", "No active round")])],
                "The next scheduled event will be announced in this group.",
            )
        else:
            report = professional_report(
                "NUMBER CHALLENGE",
                [("Active round", [
                    ("Allowed range", f"{game['low']}–{game['high']}"),
                    ("Attempts remaining", game["guesses_left"]),
                    ("How to play", "/g 456"),
                ])],
                "Submit one whole-number guess within the displayed range.",
            )
        return await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)

    if len(args) != 1 or not re.fullmatch(r"[0-9]{1,3}", str(args[0]).strip()):
        return await msg.reply_text(small_caps_html("Usage: /g 456 — enter exactly one whole number from 100 to 999."))
    guess = int(args[0])
    if not 100 <= guess <= 999:
        return await msg.reply_text(small_caps_html("Invalid guess. Enter a number between 100 and 999."))

    winner = False
    expired = False
    no_round = False
    stale_round = False
    invalid_range = None
    hint = None
    low = high = left = secret = None

    with conn() as c:
        game = c.execute("SELECT * FROM number_games WHERE chat_id=?", (chat.id,)).fetchone()
        if not game:
            no_round = True
        elif guess < game["low"] or guess > game["high"]:
            invalid_range = (game["low"], game["high"])
        elif guess == game["secret"]:
            deleted = c.execute(
                "DELETE FROM number_games WHERE chat_id=? AND secret=? AND low=? AND high=? AND guesses_left=?",
                (chat.id, game["secret"], game["low"], game["high"], game["guesses_left"]),
            )
            winner = deleted.rowcount == 1
            stale_round = not winner
            if winner:
                c.execute(
                    "INSERT INTO users(id,name) VALUES(?,?) ON CONFLICT(id) DO NOTHING",
                    (player.id, player.first_name or "User"),
                )
                c.execute("UPDATE users SET coins=coins+2400 WHERE id=?", (player.id,))
        else:
            low, high = game["low"], game["high"]
            hint = "Higher" if guess < game["secret"] else "Lower"
            if guess < game["secret"]:
                low = guess + 1
            else:
                high = guess - 1
            left = game["guesses_left"] - 1
            if left <= 0 or low > high:
                secret = game["secret"]
                deleted = c.execute(
                    "DELETE FROM number_games WHERE chat_id=? AND secret=? AND low=? AND high=? AND guesses_left=?",
                    (chat.id, game["secret"], game["low"], game["high"], game["guesses_left"]),
                )
                expired = deleted.rowcount == 1
                stale_round = not expired
            else:
                updated = c.execute(
                    "UPDATE number_games SET low=?,high=?,guesses_left=? "
                    "WHERE chat_id=? AND secret=? AND low=? AND high=? AND guesses_left=?",
                    (low, high, left, chat.id, game["secret"], game["low"], game["high"], game["guesses_left"]),
                )
                stale_round = updated.rowcount != 1

    if invalid_range:
        return await msg.reply_text(small_caps_html(
            f"Choose a number within the current range: {invalid_range[0]}–{invalid_range[1]}."
        ))
    if no_round:
        return await msg.reply_text(small_caps_html(
            "No active number challenge is running. Wait for the next event announcement."
        ))
    if stale_round:
        return await msg.reply_text(small_caps_html(
            "The round changed while your guess was being processed. Run /g to view the latest status, then try again."
        ))

    touch(player)
    if winner:
        report = professional_report(
            "NUMBER CHALLENGE — ROUND WON",
            [("Winner", [
                ("Player", getattr(player, "full_name", None) or getattr(player, "first_name", None) or "Player"),
                ("Correct number", guess),
                ("Reward credited", "2,400 coins"),
            ])],
            "The round is now closed.",
        )
        return await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)

    if expired:
        report = professional_report(
            "NUMBER CHALLENGE — ROUND COMPLETE",
            [("Final result", [
                ("Secret number", secret),
                ("Round status", "Attempts exhausted"),
            ])],
            "A new round will be announced automatically.",
        )
        return await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)

    report = professional_report(
        "NUMBER CHALLENGE — GUESS RESULT",
        [("Attempt recorded", [
            ("Your guess", guess),
            ("Hint", hint),
            ("Updated range", f"{low}–{high}"),
            ("Attempts remaining", left),
        ])],
        "Use /g followed by one number for your next guess.",
    )
    return await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)

def render_number_game_thumbnail():
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    W, H = 1280, 720

    # Build the horizontal navy base in one scanline, then let Pillow's C-level
    # resize/compositing handle the full canvas instead of 921,600 Python writes.
    row = Image.new("RGB", (W, 1))
    row.putdata([
        (int(9 + 9 * (x / W)), int(15 + 10 * (x / W)), int(29 + 19 * (x / W)))
        for x in range(W)
    ])
    im = row.resize((W, H))

    # A soft elliptical blue glow centred near the upper-right.
    radial = Image.radial_gradient("L").resize((1800, 1400), Image.Resampling.LANCZOS)
    glow_mask = ImageOps.invert(radial).crop((-80, 610, 1200, 1330))
    glow_layer = Image.new("RGBA", (W, H), (80, 130, 205, 0))
    glow_layer.putalpha(glow_mask.point(lambda value: int(value * 0.14)))
    im = Image.alpha_composite(im.convert("RGBA"), glow_layer).convert("RGB")

    d = ImageDraw.Draw(im)
    font_dir = "/usr/share/fonts/truetype/dejavu"
    def f(name, size):
        # Try common system font locations first.
        candidates = (
            f"{font_dir}/{name}",
            "/usr/share/fonts/dejavu/" + name,
            "/usr/local/share/fonts/" + name,
        )
        for path in candidates:
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        # Pillow 10.1+ supports scalable sizing for its bundled bitmap fallback.
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            # Old Pillow cannot scale its bitmap default. Fail loudly rather than
            # silently publishing a thumbnail with tiny, unreadable text.
            raise RuntimeError("No scalable font available; upgrade Pillow to >=10.1")

    bold = "DejaVuSans-Bold.ttf"
    d.rounded_rectangle((34, 34, 1246, 686), radius=28, outline=(54, 75, 108), width=2)
    d.text((82, 72), "SAM  /  MINI GAME", font=f(bold, 22), fill=(148, 174, 213))
    d.rounded_rectangle((1000, 62, 1188, 108), radius=22, fill=(35, 54, 79), outline=(76, 104, 145), width=1)
    d.text((1094, 85), "LIVE EVENT", font=f(bold, 15), fill=(166, 204, 255), anchor="mm")

    d.text((82, 160), "GUESS", font=f(bold, 82), fill=(247, 250, 255))
    d.text((82, 248), "THE NUMBER", font=f(bold, 82), fill=(247, 250, 255))
    d.rounded_rectangle((84, 360, 164, 368), radius=4, fill=(69, 160, 255))
    d.text((82, 405), "NUMBER RANGE", font=f(bold, 20), fill=(142, 171, 215))
    d.text((78, 440), "100 - 999", font=f(bold, 104), fill=(104, 190, 255))

    d.rounded_rectangle((900, 205, 1175, 510), radius=24, fill=(31, 42, 59), outline=(145, 116, 65), width=2)
    d.text((1037, 255), "WIN REWARD", font=f(bold, 18), fill=(225, 190, 126), anchor="mm")
    d.text((1037, 335), "2,400", font=f(bold, 55), fill=(255, 255, 255), anchor="mm")
    d.text((1037, 405), "COINS", font=f(bold, 23), fill=(225, 190, 126), anchor="mm")
    d.rounded_rectangle((945, 455, 1129, 461), radius=3, fill=(177, 139, 76))

    d.line((82, 570, 1198, 570), fill=(53, 72, 101), width=2)
    d.text((84, 604), "12 GUESSES", font=f(bold, 25), fill=(235, 241, 250))
    d.text((1196, 604), "PLAY  /g 345", font=f(bold, 25), fill=(150, 199, 255), anchor="ra")
    return im

async def send_auto_number_games(bot, force=False):
    now=time.time()
    bucket=int(now//1800)
    stats = {"registered_groups": 0, "delivered": 0, "skipped": 0, "failed": 0}
    with conn() as c:
        groups=c.execute("SELECT chat_id FROM active_groups").fetchall()
    stats["registered_groups"] = len(groups)
    for row in groups:
        chat_id=row["chat_id"]
        key="number_game_bucket"
        if not force and group_state(chat_id,key)==str(bucket):
            stats["skipped"] += 1
            continue
        secret=random.randint(100,999)
        sent = None
        try:
            thumbnail=render_number_game_thumbnail()
            output=io.BytesIO()
            thumbnail.save(output,format="JPEG",quality=90,optimize=True)
            output.seek(0)
            output.name="number_challenge.jpg"
            caption=(
                "🎁 <b>NEW EVENT DROPPED</b> 🎁\n\n"
                "<blockquote>🔢 A secret 3-digit number is waiting for you!\n"
                "Guess it correctly and win <b>2,400 coins</b>.</blockquote>\n\n"
                "📍 <b>Range:</b> <code>100–999</code>\n"
                "🎯 <b>Attempts:</b> <b>12 guesses</b>\n\n"
                "💬 <b>Your move:</b> <code>/g 345</code>\n"
                "<i>Replace 345 with your guess. Good luck!</i>"
            )
            sent = await bot.send_photo(chat_id,photo=output,caption=caption,parse_mode="HTML")
            # Publish the round in storage only after Telegram confirms delivery.
            # This preserves the previous active round if sending the new event fails.
            with conn() as c:
                c.execute("INSERT INTO number_games(chat_id,secret,low,high,guesses_left,created_at) VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id) DO UPDATE SET secret=excluded.secret,low=excluded.low,high=excluded.high,guesses_left=excluded.guesses_left,created_at=excluded.created_at",
                          (chat_id,secret,100,999,12,now))
            # Replace the previous event post only after the new post is delivered.
            # Keep the last announcement ID separately: number_games is deleted
            # when a round ends, but the old Telegram post must still be replaceable.
            previous_id = group_state(chat_id, "last_number_game_message_id")
            if previous_id:
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=previous_id)
                except Exception:
                    log.warning("Could not delete previous number game post in group %s", chat_id, exc_info=True)
            with conn() as c:
                c.execute("UPDATE number_games SET message_id=? WHERE chat_id=?", (sent.message_id, chat_id))
            group_state(chat_id, "last_number_game_message_id", str(sent.message_id), True)
        except Exception as exc:
            with conn() as c:
                c.execute("DELETE FROM number_games WHERE chat_id=? AND created_at=?", (chat_id,now))
                error_text = str(exc).lower()
                if any(marker in error_text for marker in (
                    "chat not found",
                    "bot was kicked",
                    "bot is not a member",
                    "bot was blocked by the user",
                )):
                    c.execute("DELETE FROM active_groups WHERE chat_id=?", (chat_id,))
                    log.warning("Deactivated unreachable group %s after Telegram rejected delivery", chat_id)
            stats["failed"] += 1
            log.exception("Could not send automatic number game to group %s",chat_id)
            continue
        # Save the cooldown only after Telegram confirms successful delivery.
        group_state(chat_id,key,str(bucket),True)
        stats["delivered"] += 1
    return stats

async def profile(update,ctx):
    r = touch(update.effective_user)
    sections = [
        ("Account", [("Name", r["name"] or "User"), ("Telegram ID", update.effective_user.id)]),
        ("Progress", [("Level", r["level"]), ("Experience", r["xp"]), ("Daily streak", f"{r['streak']} day(s)")]),
        ("Economy", [("Coin balance", f"{r['coins']:,} coins")]),
        ("Game statistics", [("Wins / eliminations", r["kills"]), ("Losses / knockouts", r["deaths"])]),
    ]
    report = professional_report("PLAYER PROFILE", sections, "Profile statistics are based on Sam's saved account data.")
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def bal(update,ctx):
    r = touch(update.effective_user)
    report = professional_report("WALLET OVERVIEW", [
        ("Account", [("Name", r["name"] or "User"), ("Telegram ID", update.effective_user.id)]),
        ("Balance", [("Available coins", f"{r['coins']:,}")]),
    ], "Virtual coins are for in-bot features only.")
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def level_cmd(update,ctx):
    r = touch(update.effective_user)
    need = 500 + (r["level"] - 1) * 250
    report = professional_report("LEVEL & EXPERIENCE", [
        ("Current progress", [("Level", r["level"]), ("XP", f"{r['xp']:,} / {need:,}"), ("XP to next level", max(0, need-r["xp"]))]),
    ])
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def streak_cmd(update,ctx):
    r = touch(update.effective_user)
    report = professional_report("ACTIVITY STREAK", [
        ("Consistency", [("Current streak", f"{r['streak']} day(s)")]),
    ], "Keep using the daily feature to maintain your streak.")
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def rank_cmd(update,ctx):
    r = touch(update.effective_user)
    with conn() as c:
        pos = c.execute("SELECT COUNT(*)+1 AS p FROM users WHERE coins>?", (r["coins"],)).fetchone()["p"]
    report = professional_report("COMMUNITY RANK", [
        ("Leaderboard position", [( "Coin rank", f"#{pos}"), ("Coin balance", f"{r['coins']:,}")]),
    ])
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def leaderboard(update,ctx):
    touch(update.effective_user)
    with conn() as c:
        rows = c.execute("SELECT name,level,xp FROM users ORDER BY level DESC,xp DESC LIMIT 10").fetchall()
    entries = [(f"#{i}", f"{row['name'] or 'User'} · Level {row['level']} · {row['xp']:,} XP") for i,row in enumerate(rows,1)]
    report = professional_report("TOP PLAYER LEADERBOARD", [("Top 10 by level and XP", entries or [("Status", "No player records yet")])])
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def top(update,ctx):
    touch(update.effective_user)
    with conn() as c:
        rows = c.execute("SELECT name,coins FROM users ORDER BY coins DESC LIMIT 10").fetchall()
    entries = [(f"#{i}", f"{row['name'] or 'User'} · {row['coins']:,} coins") for i,row in enumerate(rows,1)]
    report = professional_report("TOP WALLET LEADERBOARD", [("Top 10 by coin balance", entries or [("Status", "No player records yet")])])
    await update.effective_message.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)

async def daily(update,ctx):
    r=touch(update.effective_user); now=time.time()
    if now-(r["daily_at"] or 0)<86400: return await update.message.reply_text(small_caps_html("⏳ Your daily reward is available once every 24 hours."))
    n=random.randint(250,500)
    with conn() as c: c.execute("UPDATE users SET coins=coins+?,daily_at=? WHERE id=?",(n,now,r["id"]))
    await update.message.reply_text(small_caps_html(f"🎁 +{n} coins!")); await sticker(ctx.bot,"happy",update.effective_chat.id)

async def work(update,ctx):
    r=touch(update.effective_user); now=time.time()
    if now-(r["work_at"] or 0)<1800: return await update.message.reply_text(small_caps_html("⏳ Work cooldown is 30 minutes."))
    n=random.randint(100,300)
    with conn() as c: c.execute("UPDATE users SET coins=coins+?,work_at=? WHERE id=?",(n,now,r["id"]))
    await update.message.reply_text(small_caps_html(f"💼 +{n} coins!"))

async def give(update,ctx):
    touch(update.effective_user); t=target(update)
    if not t or not ctx.args: return await update.message.reply_text(small_caps_html("Reply to a user’s message and use /give 100."))
    try: n=int(ctx.args[0]); assert n>0
    except Exception: return await update.message.reply_text(small_caps_html("Usage: /give 100"))
    if t.is_bot or t.id==update.effective_user.id: return await update.message.reply_text(small_caps_html("You cannot transfer coins to yourself or a bot."))
    me,them=user(update.effective_user),user(t)
    if me["coins"]<n: return await update.message.reply_text(small_caps_html("❌ Not enough coins."))
    with conn() as c:
        c.execute("UPDATE users SET coins=coins-? WHERE id=?",(n,me["id"]))
        c.execute("UPDATE users SET coins=coins+? WHERE id=?",(n,them["id"]))
    await update.message.reply_text(small_caps_html(f"💸 {mention(update.effective_user)} gave <b>{n}</b> coins to {mention(t)}."),parse_mode="HTML")

async def rob(update,ctx):
    touch(update.effective_user); t=target(update)
    if not t or t.is_bot or t.id==update.effective_user.id: return await update.message.reply_text(small_caps_html("Reply to another member’s message and use /rob."))
    me,them=user(update.effective_user),user(t); now=time.time()
    if not me["alive"]: return await update.message.reply_text(small_caps_html("💀 You have been eliminated. Ask another player to use /revive on you."))
    if not them["alive"]: return await update.message.reply_text(small_caps_html("That player has already been eliminated."))
    if now-(me["rob_at"] or 0)<600: return await update.message.reply_text(small_caps_html("⏳ The /rob cooldown is 10 minutes."))
    if (them["protection_until"] or 0)>now: return await update.message.reply_text(small_caps_html("🛡️ Protection ne game robbery block kar di!"))
    n=min(them["coins"],random.randint(50,250))
    with conn() as c:
        c.execute("UPDATE users SET coins=coins+?,rob_at=? WHERE id=?",(n,now,me["id"]))
        c.execute("UPDATE users SET coins=coins-? WHERE id=?",(n,them["id"]))
    await update.message.reply_text(small_caps_html(f"💰 {mention(update.effective_user)} won {n} game coins from {mention(t)}!"),parse_mode="HTML")
    await sticker(ctx.bot,"troll",update.effective_chat.id)

async def kill(update,ctx):
    touch(update.effective_user); t=target(update)
    if not t or t.is_bot or t.id==update.effective_user.id: return await update.message.reply_text(small_caps_html("Reply to another member’s message and use /kill (fictional game)."))
    me,them=user(update.effective_user),user(t)
    if not me["alive"]: return await update.message.reply_text(small_caps_html("💀 You have been eliminated."))
    if not them["alive"]: return await update.message.reply_text(small_caps_html("That player has already been eliminated."))
    if (them["protection_until"] or 0)>time.time(): return await update.message.reply_text(small_caps_html("🛡️ Protection ne game move block kar di."))
    with conn() as c:
        c.execute("UPDATE users SET alive=0,deaths=deaths+1 WHERE id=?",(t.id,))
        c.execute("UPDATE users SET kills=kills+1 WHERE id=?",(me["id"],))
    await update.message.reply_text(small_caps_html(f"🎮 {mention(update.effective_user)} eliminated {mention(t)} in the game!"),parse_mode="HTML")
    await sticker(ctx.bot,"slap",update.effective_chat.id)

async def revive(update,ctx):
    touch(update.effective_user); t=target(update)
    if not t or t.is_bot: return await update.message.reply_text(small_caps_html("Reply to an eliminated player’s message and use /revive."))
    me,them=user(update.effective_user),user(t)
    if them["alive"]: return await update.message.reply_text(small_caps_html("That player is already active."))
    if me["coins"]<300: return await update.message.reply_text(small_caps_html("❌ You need 300 coins to use /revive."))
    with conn() as c:
        c.execute("UPDATE users SET coins=coins-300 WHERE id=?",(me["id"],))
        c.execute("UPDATE users SET alive=1 WHERE id=?",(t.id,))
    await update.message.reply_text(small_caps_html(f"✨ {mention(update.effective_user)} revived {mention(t)}!"),parse_mode="HTML")
    await sticker(ctx.bot,"welcome",update.effective_chat.id)

async def protect(update,ctx):
    r=touch(update.effective_user)
    try: hours=int(ctx.args[0]) if ctx.args else 1
    except ValueError: hours=0
    if hours not in (1,24,48): return await update.message.reply_text(small_caps_html("Usage: /protect 1, /protect 24 or /protect 48"))
    if r["coins"]<400: return await update.message.reply_text(small_caps_html("❌ Protection costs 400 coins."))
    with conn() as c: c.execute("UPDATE users SET coins=coins-400,protection_until=? WHERE id=?",(time.time()+hours*3600,r["id"]))
    await update.message.reply_text(small_caps_html(f"🛡️ Game protection active for {hours} hour(s)."))

async def puzzle(update,ctx):
    touch(update.effective_user); q,a=random.choice(PUZZLES); ctx.user_data["puzzle_answer"]=a
    await update.message.reply_text(small_caps_html(f"🧩 <b>Puzzle:</b>\n{html.escape(q)}\n\nSend your answer in the chat."),parse_mode="HTML")

WINS=[(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]
def ttt_kb(b):
    return InlineKeyboardMarkup([[InlineKeyboardButton(b[r*3+c] if b[r*3+c]!=" " else "·",callback_data=f"ttt:{r*3+c}",style="primary") for c in range(3)] for r in range(3)])

async def tictactoe(update,ctx):
    touch(update.effective_user); t=target(update); me=update.effective_user
    if not t or t.is_bot or t.id==me.id: return await update.message.reply_text(small_caps_html("Reply to another member’s message and use /tictactoe."))
    st={"b":[" "]*9,"p":[me,t],"turn":0}
    msg=await update.message.reply_text(small_caps_html(f"🎮 Tic-Tac-Toe\n❌ {mention(me)} vs ⭕ {mention(t)}\n\nTurn: {mention(me)}"),parse_mode="HTML",reply_markup=ttt_kb(st["b"]))
    GAMES[(msg.chat_id,msg.message_id)]=st

async def ttt_move(update,ctx):
    q=update.callback_query; key=(q.message.chat_id,q.message.message_id); st=GAMES.get(key)
    if not st: return await q.answer("This game has ended.",show_alert=True)
    cur=st["p"][st["turn"]]
    if q.from_user.id!=cur.id: return await q.answer("It is not your turn yet.",show_alert=True)
    i=int(q.data.split(":")[1])
    if st["b"][i]!=" ": return await q.answer("That space is already occupied.",show_alert=True)
    await q.answer(); st["b"][i]="❌" if st["turn"]==0 else "⭕"
    head=f"🎮 Tic-Tac-Toe\n❌ {mention(st['p'][0])} vs ⭕ {mention(st['p'][1])}\n\n"
    if any(st["b"][a]==st["b"][b]==st["b"][c]!=" " for a,b,c in WINS):
        GAMES.pop(key,None); return await q.edit_message_text(small_caps_html(head+f"🏆 {mention(cur)} jeet gaya!"),parse_mode="HTML",reply_markup=ttt_kb(st["b"]))
    if " " not in st["b"]:
        GAMES.pop(key,None); return await q.edit_message_text(small_caps_html(head+"🤝 Draw!"),parse_mode="HTML",reply_markup=ttt_kb(st["b"]))
    st["turn"]^=1
    await q.edit_message_text(small_caps_html(head+f"Turn: {mention(st['p'][st['turn']])}"),parse_mode="HTML",reply_markup=ttt_kb(st["b"]))

async def action(update,ctx):
    msg=update.effective_message
    chat=update.effective_chat
    user=update.effective_user
    if not msg or not msg.text or not chat or not user:
        return
    touch(user)
    cmd=msg.text.split()[0].lstrip("/").split("@")[0].lower()
    if cmd not in ACTIONS:
        return
    me,them,rid=action_mentions(update,ctx)
    if not me:
        return
    text=ACTION_TARGET[cmd].format(me=me,them=them) if them else ACTIONS[cmd]
    await ctx.bot.send_message(chat_id=chat.id,text=small_caps_html(text),parse_mode="HTML",reply_to_message_id=rid)
    await sticker(ctx.bot,cmd,chat.id,rid)

async def broadcast(update,ctx):
    if update.effective_user.id not in OWNER_IDS: return await update.message.reply_text(small_caps_html("⛔ Owner only."))
    if not ctx.args: return await update.message.reply_text(small_caps_html("Usage: /broadcast your message"))
    with conn() as c: ids=c.execute("SELECT id FROM users").fetchall()
    sent=0
    for row in ids:
        try: await ctx.bot.send_message(row["id"]," ".join(ctx.args),parse_mode=None); sent+=1; await asyncio.sleep(.04)
        except Exception: pass
    await update.message.reply_text(small_caps_html(f"📢 Broadcast sent to {sent} users."))

async def delete_replied_message(update,ctx):
    msg=update.effective_message
    chat=update.effective_chat
    if not msg or not chat or chat.type not in ("group","supergroup"):
        if msg: await msg.reply_text(small_caps_html("⛔ <b>GROUP ONLY</b>\nUse this command in a group."))
        return
    if not msg.reply_to_message:
        return await msg.reply_text(small_caps_html("⚠️ <b>MESSAGE REQUIRED</b>\nReply to the message you want to delete, then use /d or .d."),parse_mode="HTML")
    if not await group_admin(update,ctx,require_bot_admin=True):
        return
    try:
        bot_member=await ctx.bot.get_chat_member(chat.id,ctx.bot.id)
        if not getattr(bot_member,"can_delete_messages",False):
            return await msg.reply_text(small_caps_html("⚠️ <b>DELETE PERMISSION REQUIRED</b>\nGive Sam the Delete Messages admin permission."),parse_mode="HTML")
        await ctx.bot.delete_message(chat.id,msg.reply_to_message.message_id)
        try:
            await ctx.bot.delete_message(chat.id,msg.message_id)
        except Exception:
            pass
    except Exception:
        log.exception("Message deletion failed in chat %s",chat.id)
        return await msg.reply_text(small_caps_html("❌ <b>DELETE FAILED</b>\nTelegram could not delete that message. Check Sam's Delete Messages permission and message age."),parse_mode="HTML")


async def safe_delete_shortcut(update,ctx):
    try:
        await delete_replied_message(update,ctx)
    except Exception:
        log.exception("Dot delete shortcut failed")
        msg=update.effective_message
        if msg:
            await msg.reply_text(small_caps_html("❌ <b>DELETE FAILED</b>\nCould not delete the selected message."),parse_mode="HTML")


async def ban_one(update,ctx):
    msg=update.effective_message
    if not await group_admin(update,ctx,require_bot_admin=True):
        return
    # Do not treat a reply to Sam's own warning message as a request to moderate Sam.
    if not ctx.args and replied_user(update) and replied_user(update).id == ctx.bot.id:
        return await msg.reply_text(small_caps_html("⚠️ <b>TARGET REQUIRED</b>\nReply to the actual member's message or provide their @username / Telegram user ID."),parse_mode="HTML")
    user_obj,error=await resolve_moderation_target(update,ctx,ctx.args)
    if error:
        return await msg.reply_text(small_caps_html("⚠️ <b>BAN NOT COMPLETED</b>\n"+html.escape(error)),parse_mode="HTML")
    if not user_obj:
        return await msg.reply_text(small_caps_html("⚠️ <b>TARGET REQUIRED</b>\nReply to the member or provide a valid Telegram user ID/mention."),parse_mode="HTML")
    if is_protected_moderation_target(user_obj.id,ctx.bot.id):
        return await msg.reply_text(small_caps_html(protected_moderation_reply("ban")))
    reason_line=moderation_reason_line(moderation_reason(update,ctx,"ban"))
    if user_obj.id==update.effective_user.id:
        return await msg.reply_text(small_caps_html("⛔ <b>ACTION DENIED</b>\nYou cannot ban yourself."))
    try:
        member=await ctx.bot.get_chat_member(update.effective_chat.id,user_obj.id)
        if member.status in ("administrator","creator"):
            return await msg.reply_text(small_caps_html("⛔ <b>ADMIN TARGET</b>\nDemote this member before banning."),parse_mode="HTML")
        await ctx.bot.ban_chat_member(update.effective_chat.id,user_obj.id)
        return await msg.reply_text(small_caps_html(
            "🚫 <b>USER BANNED</b>\n"
            f"👤 User: {mention(user_obj)}\n"
            f"🆔 ID: <code>{user_obj.id}</code>\n"
            f"📍 Group: <b>{html.escape(update.effective_chat.title or 'this group')}</b>\n"
            f"🛡️ Action by: {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    except Exception as exc:
        log.exception("Ban failed in chat %s for user %s",update.effective_chat.id,user_obj.id)
        reason=str(exc).lower()
        if "not enough rights" in reason or "administrator rights" in reason:
            message="Missing permission: enable <b>Ban Users</b> for Sam."
        elif "user not found" in reason or "participant_id_invalid" in reason:
            message="Telegram could not verify this member in the group."
        else:
            message="Telegram rejected the ban request."
        return await msg.reply_text(small_caps_html("❌ <b>BAN FAILED</b>\n"+html.escape(message)),parse_mode="HTML")

async def banall(update,ctx):
    if update.effective_user.id not in OWNER_IDS or update.effective_chat.type not in ("group","supergroup"): return
    kb=InlineKeyboardMarkup([[InlineKeyboardButton("CONFIRM",callback_data="banall:yes",style="danger"),
                             InlineKeyboardButton("CANCEL",callback_data="banall:no",style="primary")]])
    await update.message.reply_text(small_caps_html("This will ban every tracked non-admin member of this group. Confirm only if you really intend this."),reply_markup=kb)

async def banall_confirm(update,ctx):
    q=update.callback_query
    if q.from_user.id not in OWNER_IDS: return await q.answer("Owner only.",show_alert=True)
    if q.data=="banall:no":
        await q.answer("Cancelled.")
        return await q.edit_message_text("Bulk ban cancelled.")
    await q.answer("Processing…")
    chat=q.message.chat
    try:
        admins=await ctx.bot.get_chat_administrators(chat.id)
        admin_ids={a.user.id for a in admins}
    except Exception as e:
        return await q.edit_message_text(f"Could not read group admins: {e}")
    with conn() as c: rows=c.execute("SELECT id FROM users").fetchall()
    count=0
    for row in rows:
        uid=row["id"]
        if uid in admin_ids or uid in OWNER_IDS or uid==ctx.bot.id: continue
        try:
            member=await ctx.bot.get_chat_member(chat.id,uid)
            if member.status in ("member","restricted"):
                await ctx.bot.ban_chat_member(chat.id,uid)
                count+=1
                await asyncio.sleep(.5)
        except Exception:
            pass
    await q.edit_message_text(f"Bulk moderation finished. Banned {count} tracked member(s).")

async def unban_one(update,ctx):
    msg=update.effective_message
    if not await group_admin(update,ctx,require_bot_admin=True):
        return
    user_obj,error=await resolve_moderation_target(update,ctx,ctx.args)
    if error:
        return await msg.reply_text(small_caps_html("⚠️ "+html.escape(error)))
    if is_protected_moderation_target(user_obj.id,ctx.bot.id):
        return await msg.reply_text(small_caps_html(protected_moderation_reply("unban")))
    reason_line=moderation_reason_line(moderation_reason(update,ctx,"unban"))
    try:
        await ctx.bot.unban_chat_member(update.effective_chat.id,user_obj.id,only_if_banned=True)
        return await msg.reply_text(small_caps_html(
            "✅ <b>USER UNBANNED</b>\n"
            f"👤 User: {mention(user_obj)}\n"
            f"🆔 ID: <code>{user_obj.id}</code>\n"
            f"📍 Group: <b>{html.escape(update.effective_chat.title or 'this group')}</b>"
            f"{reason_line}"),
            parse_mode="HTML")
    except Exception:
        log.exception("Unban failed in chat %s",update.effective_chat.id)
        return await msg.reply_text(small_caps_html("❌ <b>UNBAN FAILED</b>\nTelegram could not complete the request. Verify the user ID and Sam's administrator permissions."),parse_mode="HTML")

async def say(update,ctx):
    if update.effective_user.id not in OWNER_IDS or not ctx.args: return
    reply_id=update.message.reply_to_message.message_id if update.message.reply_to_message else None
    try: await update.message.delete()
    except Exception: pass
    await ctx.bot.send_message(update.effective_chat.id," ".join(ctx.args),parse_mode=None,reply_to_message_id=reply_id)

def clean_name(raw):
    t=unicodedata.normalize("NFKC",raw or "")
    words=re.sub(r"[^A-Za-z\u0900-\u097F ]+"," ",t).split()
    cand=[w for w in words if len(w)>=3] or [w for w in words if len(w)>=2]
    return cand[0].capitalize() if cand else "dost"

def display_name(u):
    with conn() as c: row=c.execute("SELECT nick FROM nicks WHERE user_id=?",(u.id,)).fetchone()
    return row["nick"] if row and row["nick"] else clean_name(u.first_name or u.username or "dost")

def save_nick(uid,text):
    m=re.search(r"(?:mera\s+(?:naam|name)\s+|my\s+name\s+is\s+)([A-Za-z\u0900-\u097F]{2,20})",text,re.I)
    if m and m.group(1).lower() not in {"kya","kaun","batao","bata","hai","nhi","nahi"}:
        with conn() as c: c.execute("INSERT INTO nicks(user_id,nick) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET nick=excluded.nick",(uid,m.group(1).capitalize()))

def quick_answer(text,name):
    t=text.lower()
    if re.search(r"\b(are you|r u|tum|tu|aap)\b.{0,35}\b(ai|bot|robot|human|insaan)\b|\b(ai|bot|robot|human|insaan)\b.{0,35}\b(ho|hai|are|your)\b",t):
        return "Haan, main Sam hoon—AI assistant. 😌"
    if re.search(r"\b(mera|meri|mere|my)\b",t) and re.search(r"\b(naam|name)\b",t) and re.search(r"(kya|batao|bata|yaad|pata|what|know)",t):
        return f"Tumhara naam {name} hai! Dekha, yaad hai mujhe 😌"
    if re.search(r"(?:tera|tumhara|tumhra|teri|aapka)\s+(?:naam|name)\s+(?:kya\s+hai|kya|batao|bata|yaad\s+hai)|(?:what(?:'s| is)\s+your\s+name|your\s+name\s*\?)|(?:naam|name)\s+(?:kya\s+hai|kya\s+batao)|(?:tu|tum)\s+kaun\s+hai|who\s+are\s+you|kaun\s+ho|kon\s+ho",t):
        return "Mera naam Sam hai! Naam yaad rakhna 😤"
    if re.search(r"(owner|malik|creator|developer)|kisne\s+(banaya|bnaya|banai)|who (made|created|built) you",t):
        return f"Mere owner {OWNER_USERNAME} hain. 😌"
    return None

TECHNICAL_IDENTITY_RE = re.compile(r"(?i)\b(openai|groq|cloud\s+servers?|servers?|hosted|hosting|deployment|deployed|gpt[- ]?oss|llama[- ]?4|api provider)\b")

async def safe_reply_text(message, text, **kwargs):
    """Reply normally, falling back to a standalone message if the quoted
    Telegram message has disappeared."""
    try:
        return await message.reply_text(text, **kwargs)
    except BadRequest as exc:
        if "message to be replied not found" not in str(exc).lower():
            raise
        kwargs.pop("reply_to_message_id", None)
        kwargs.pop("do_quote", None)
        return await message.get_bot().send_message(
            chat_id=message.chat_id, text=text, **kwargs
        )


def clean_sam_reply(reply):
    # Remove infrastructure-only sentences, but never replace a real model response
    # with the old generic "reply stuck" message.
    original = (reply or "").strip()
    if not original:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", original)
    kept = [part for part in parts if part and not TECHNICAL_IDENTITY_RE.search(part)]
    cleaned = " ".join(kept).strip()
    if not cleaned:
        log.warning("AI response was fully matched by the infrastructure filter; preserving the original response")
        return original
    return cleaned


async def ai_reply(history,name):
    if not KEY:
        log.error("Groq API key is not configured")
        return "Mera reply system abhi available nahi hai. Owner ko configuration check karni hogi."

    # Remove old assistant messages that accidentally contain infrastructure details.
    safe_history = [
        item for item in history
        if item.get("role") != "assistant"
        or not TECHNICAL_IDENTITY_RE.search(item.get("content", ""))
    ]
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "system",
                "content": SYSTEM + f" User ka naam {name} hai; naturally use karo. Never mention AI providers, model names, servers, or hosting unless the user explicitly asks. If asked whether you are AI, answer only that you are Sam, an AI assistant; do not append infrastructure details."
            },
            *safe_history
        ],
        "max_tokens": 400,
        "temperature": 0.8,
    }

    # Retry transient provider/network failures within the Vercel function time limit.
    retryable_statuses = {408, 425, 429, 500, 502, 503, 504}
    for attempt in range(2):
        try:
            client = await get_groq_http_client()
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {KEY}"},
                json=payload,
            )

            if response.status_code in retryable_statuses:
                log.warning(
                    "Groq temporary HTTP %s on attempt %s/2",
                    response.status_code,
                    attempt + 1,
                )
                if attempt < 1:
                    retry_after = response.headers.get("retry-after", "")
                    try:
                        delay = min(max(float(retry_after), 0.5), 3.0)
                    except (TypeError, ValueError):
                        delay = 0.8 * (attempt + 1)
                    await asyncio.sleep(delay)
                    continue
                if response.status_code == 429:
                    return "Abhi messages ka load zyada hai. Thodi der baad phir baat karte hain. 😅"
                return "Reply service abhi temporary busy hai. Thodi der baad ek baar ping karna. 😅"

            response.raise_for_status()
            data = response.json()
            choices = data.get("choices") or []
            raw = (
                (choices[0].get("message") or {}).get("content") or ""
                if choices else ""
            ).strip()

            if not raw:
                log.warning("Groq returned an empty assistant response on attempt %s/2", attempt + 1)
                if attempt < 1:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                return "Tumhara message mil gaya, lekin jawab abhi generate nahi hua. Ek baar phir poochna. 😅"

            # Keep the real answer if the safety filter would otherwise erase it.
            return clean_sam_reply(raw) or raw

        except (httpx.TimeoutException, httpx.TransportError) as exc:
            log.warning(
                "Groq network/timeout error on attempt %s/2: %s",
                attempt + 1,
                type(exc).__name__,
            )
            if attempt < 1:
                await asyncio.sleep(0.8 * (attempt + 1))
                continue
            return "Reply service se connection abhi nahi ban paaya. Thodi der baad phir try karna. 😅"
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            log.error("Groq rejected the request with HTTP status %s", status)
            return "Mera reply system abhi request process nahi kar pa raha. Thodi der baad phir try karna. 😅"
        except (ValueError, KeyError, TypeError):
            log.exception("Groq returned an invalid response payload")
            if attempt < 1:
                await asyncio.sleep(0.5 * (attempt + 1))
                continue
            return "Reply banate waqt response format issue aa gaya. Ek baar phir message bhejna. 😅"
        except Exception:
            log.exception("Unexpected Groq response failure")
            return "The response service is temporarily unavailable. Please try again shortly. 😅"

    return "The response service is temporarily unavailable. Please try again shortly. 😅"

def load_chat_history(chat_id,user_id,limit=20):
    with conn() as c:
        rows=c.execute(
            "SELECT role,content FROM chat_history WHERE chat_id=? AND user_id=? ORDER BY created_at DESC LIMIT ?",
            (chat_id,user_id,limit)
        ).fetchall()
    return [{"role":row["role"],"content":row["content"]} for row in reversed(rows)]

def save_chat_turns(chat_id,user_id,user_text,assistant_text):
    now=time.time()
    with conn() as c:
        c.execute(
            "INSERT INTO chat_history(chat_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)",
            (chat_id,user_id,"user",user_text[:3000],now)
        )
        c.execute(
            "INSERT INTO chat_history(chat_id,user_id,role,content,created_at) VALUES(?,?,?,?,?)",
            (chat_id,user_id,"assistant",assistant_text[:4000],now+0.000001)
        )
        c.execute(
            "DELETE FROM chat_history WHERE chat_id=? AND user_id=? AND created_at NOT IN "
            "(SELECT created_at FROM chat_history WHERE chat_id=? AND user_id=? ORDER BY created_at DESC LIMIT 24)",
            (chat_id,user_id,chat_id,user_id)
        )

def build_decorative_name_variants(target_name, round_index=0):
    """Build readable mixed-script name styles using stable, per-letter mappings."""
    # Each row is a coherent visual family, not random substitutions. The glyphs
    # are selected by character position so a changed input always changes output.
    families = [
        {
            "a":"ɑ", "b":"ь", "c":"ᴄ", "d":"ժ", "e":"ᴇ", "f":"ғ", "g":"ɢ",
            "h":"ӈ", "i":"ɪ", "j":"ᴊ", "k":"ᴋ", "l":"ʟ", "m":"ო", "n":"ո",
            "o":"ᴏ", "p":"ᴘ", "q":"ҩ", "r":"ʀ", "s":"ꜱ", "t":"ᴛ", "u":"ᴜ",
            "v":"ᴠ", "w":"ᴡ", "x":"х", "y":"ʏ", "z":"ᴢ",
        },
        {
            "a":"ᥲ", "b":"ᖯ", "c":"ϲ", "d":"ԁ", "e":"ɛ", "f":"ƒ", "g":"ɡ",
            "h":"һ", "i":"ι", "j":"ј", "k":"κ", "l":"ӏ", "m":"ṃ", "n":"п",
            "o":"օ", "p":"р", "q":"զ", "r":"г", "s":"ѕ", "t":"т", "u":"υ",
            "v":"ν", "w":"ω", "x":"χ", "y":"у", "z":"ζ",
        },
        {
            "a":"𝒂", "b":"𝒃", "c":"𝒄", "d":"𝒅", "e":"𝒆", "f":"𝒇", "g":"𝒈",
            "h":"𝒉", "i":"𝒊", "j":"𝒋", "k":"𝒌", "l":"𝒍", "m":"𝒎", "n":"𝒏",
            "o":"𝒐", "p":"𝒑", "q":"𝒒", "r":"𝒓", "s":"𝒔", "t":"𝒕", "u":"𝒖",
            "v":"𝒗", "w":"𝒘", "x":"𝒙", "y":"𝒚", "z":"𝒛",
        },
        {
            "a":"𝖆", "b":"𝖇", "c":"𝖈", "d":"𝖉", "e":"𝖊", "f":"𝖋", "g":"𝖌",
            "h":"𝖍", "i":"𝖎", "j":"𝖏", "k":"𝖐", "l":"𝖑", "m":"𝖒", "n":"𝖓",
            "o":"𝖔", "p":"𝖕", "q":"𝖖", "r":"𝖗", "s":"𝖘", "t":"𝖙", "u":"𝖚",
            "v":"𝖛", "w":"𝖜", "x":"𝖝", "y":"𝖞", "z":"𝖟",
        },
    ]
    upper = {
        "a":"𝐀", "b":"𝐁", "c":"𝐂", "d":"𝐃", "e":"𝐄", "f":"𝐅", "g":"𝐆",
        "h":"𝐇", "i":"𝐈", "j":"𝐉", "k":"𝐊", "l":"𝐋", "m":"𝐌", "n":"𝐍",
        "o":"𝐎", "p":"𝐏", "q":"𝐐", "r":"𝐑", "s":"𝐒", "t":"𝐓", "u":"𝐔",
        "v":"𝐕", "w":"𝐖", "x":"𝐗", "y":"𝐘", "z":"𝐙",
    }
    prefixes = (
        "⎯꯭̽🍁⃪꯭ ⁠⁠⁠",
        "⎯꯭̽",
        "⎯⁠⁠⁠",
        "⎯⃪꯭̽",
    )
    suffixes = ("ᥫ᭡≛", "🍁ᚚᚖᚗ", "ᚖᚗ", "̈ᥫ᭡≛")
    # Sparse, deliberate marks; never attach a mark to spaces, digits or punctuation.
    mark_patterns = (("꯭", "͞", "꯭"), ("⃪", "⃖̈"), ("፝֟", "̈"), ("꯭", "̤", "͙"))
    name = str(target_name or "").strip()
    if not name:
        return []
    round_index = int(round_index) % 4
    variants = []
    for variant_index, family in enumerate(families):
        style_index = (variant_index + round_index) % 4
        rendered = []
        letter_position = 0
        for char in name:
            if char.isalpha() and char.lower() in family:
                glyph = upper[char.lower()] if char.isupper() else family[char.lower()]
                rendered.append(glyph)
                # Attach one light decorative mark every few letters, not on every glyph.
                if letter_position % 3 == (style_index % 3):
                    pattern = mark_patterns[style_index]
                    rendered.append(pattern[(letter_position // 3) % len(pattern)])
                letter_position += 1
            else:
                rendered.append(char)
        variants.append(prefixes[style_index] + "".join(rendered) + suffixes[style_index])
    return variants


async def chat_reply(update,ctx):
    msg=update.message
    if not msg or not msg.text or msg.text.startswith("/"): return
    answer=ctx.user_data.get("puzzle_answer")
    if answer and update.effective_chat.type in ("group","supergroup"):
        if msg.text.strip().lower()==answer:
            ctx.user_data.pop("puzzle_answer",None)
            with conn() as c: c.execute("UPDATE users SET coins=coins+50 WHERE id=?",(update.effective_user.id,))
            return await msg.reply_text("🎉 Correct answer! **+50 coins** added to your balance.",parse_mode="Markdown")
        return await msg.reply_text("That is not correct. Try again, or use /puzzle for a new question.",parse_mode=None)
    # Font/name formatting is a local utility and should work in groups
    # without requiring a Sam mention or reply.
    is_style_request = bool(re.search(
        r"(?i)(?:aise\s+(?:hi\s+)?style|iss?\s+(?:font|fount|style)|same\s+style|font|fount|name\s+likho|likh\s+do)",
        msg.text
    ))
    if update.effective_chat.type!="private":
        to_bot=msg.reply_to_message and msg.reply_to_message.from_user and msg.reply_to_message.from_user.id==ctx.bot.id
        mentions_bot=bool(re.search(r"(?<![\w])sam(?![\w])",msg.text,re.IGNORECASE))
        username_mention=f"@{BOT_USERNAME}".lower() in msg.text.lower()
        if not (to_bot or mentions_bot or username_mention or is_style_request): return

        # Filters and blacklist are answered by group_text_tools. Skip AI here
        # so one group message cannot trigger both a filter response and Sam's AI.
        import json
        group_text = msg.text.lower()
        blocked_words = json.loads(group_state(update.effective_chat.id, "blacklist") or "[]")
        if any(word and word in group_text for word in blocked_words):
            return
        filters_data = json.loads(group_state(update.effective_chat.id, "filters") or "{}")
        if any(word and word in group_text for word in filters_data):
            return

    touch(update.effective_user); key=(update.effective_chat.id,update.effective_user.id)
    save_nick(update.effective_user.id,msg.text); name=display_name(update.effective_user)
    answer=ctx.user_data.pop("puzzle_answer",None)
    if answer:
        if msg.text.strip().lower()==answer:
            with conn() as c: c.execute("UPDATE users SET coins=coins+50 WHERE id=?",(update.effective_user.id,))
            return await msg.reply_text("🎉 Correct answer! +50 coins added to your balance.",parse_mode=None)
        ctx.user_data["puzzle_answer"]=answer
        return await msg.reply_text("That is not correct. Try again, or use /puzzle for a new question.")
    history=load_chat_history(update.effective_chat.id,update.effective_user.id)
    history.append({"role":"user","content":msg.text[:3000]})

    # Sammi is the configured malkin; handle questions and corrections locally.
    malkin_correction = bool(
        re.search(r"(?i)@Awwner_of_tg", msg.text)
        and re.search(r"(?i)\bmalkin\b", msg.text)
        and re.search(r"(?i)(yaad\s+kar|remember|yeh\s+hai|yahi\s+hai)", msg.text)
    )
    malkin_question = bool(re.search(
        r"(?i)\bmalkin\b|\bowner\s+ki\s+malkin\b",
        msg.text
    ))
    if malkin_correction:
        local_answer = "Achha, yaad rakh liya — Sammi (@Awwner_of_tg) meri malkin hain."
        save_chat_turns(update.effective_chat.id,update.effective_user.id,msg.text,local_answer)
        return await msg.reply_text(local_answer,parse_mode=None)
    if malkin_question:
        owner_malkin_question = bool(re.search(
            r"(?i)\bowner(?:\s+ki|\s+ke)?\s+malkin\b|\bmalkin\s+(?:mere|hamare)\s+owner\b",
            msg.text
        ))
        if owner_malkin_question:
            local_answer = f"Mere owner {OWNER_USERNAME} aur meri, dono ki malkin Sammi hain — @Awwner_of_tg"
        else:
            local_answer = "Meri malkin Sammi hain — @Awwner_of_tg"
        save_chat_turns(update.effective_chat.id,update.effective_user.id,msg.text,local_answer)
        return await msg.reply_text(local_answer,parse_mode=None)

    # Handle decorative-name/font requests locally; never send these to the AI fallback.
    text_lower = msg.text.strip().lower()
    font_trigger = bool(re.search(
        r"(?i)\b(font|fount|fon[t]?|style|stylish)\b|name\s+(?:ka|ke\s+liye)\s*(?:font|style)?",
        msg.text
    ))
    refinement_trigger = bool(re.search(
        r"(?i)\b(?:aur|or|more|different|alag|dusra|doosra|another|again|dobara|naya|new|better|stylish|ache|achhe)\b",
        msg.text
    ))
    # A bare replacement name should work after the first font request.
    bare_name_after_font = bool(
        ctx.user_data.get("last_font_name")
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9 .'-]{0,39}", msg.text.strip())
    )
    is_font_request = font_trigger or (refinement_trigger and bool(ctx.user_data.get("last_font_name"))) or bare_name_after_font
    if is_font_request:
        target_name = None
        patterns = [
            r"(?i)\b(?:font|fount|fon[t]?|style|stylish)\s+(?:do|banao|dikhao|for|of)?\s*([a-z][a-z0-9_-]{1,20})\b",
            r"(?i)\b([a-z][a-z0-9_-]{1,20})\s+(?:name\s+)?(?:ke\s+liye|ka\s+font|ki\s+font|name)\b",
            r"(?i)\b(?:for|of|ke\s+liye|mein|me)\s+([a-z][a-z0-9_-]{1,20})\b",
            r"(?i)\b([a-z][a-z0-9_-]{1,20})\s+(?:likho|likh\s+do)\b",
        ]
        for pattern in patterns:
            match = re.search(pattern, msg.text)
            if match:
                candidate = match.group(1).strip()
                if candidate.lower() not in {"do", "banao", "dikhao", "name", "font", "fount", "style", "stylish"}:
                    target_name = candidate
                    break
        if not target_name and bare_name_after_font:
            target_name = msg.text.strip()
        if not target_name:
            target_name = ctx.user_data.get("last_font_name")
        if not target_name:
            for item in reversed(history[:-1]):
                if item.get("role") != "user":
                    continue
                previous = item.get("content", "")
                for pattern in patterns:
                    match = re.search(pattern, previous)
                    if match:
                        candidate = match.group(1).strip()
                        if candidate.lower() not in {"do", "banao", "dikhao", "name", "font", "fount", "style", "stylish"}:
                            target_name = candidate
                            break
                if target_name:
                    break
        if target_name:
            ctx.user_data["last_font_name"] = target_name
            round_index = int(ctx.user_data.get("last_font_round", 0)) % 4
            variants = build_decorative_name_variants(target_name, round_index)
            ctx.user_data["last_font_round"] = (round_index + 1) % 4
            local_answer = "\n".join(variants)
            save_chat_turns(update.effective_chat.id,update.effective_user.id,msg.text,local_answer)
            return await msg.reply_text(local_answer,parse_mode=None)
        return await msg.reply_text("Which name would you like styled? Send it to receive four design options.",parse_mode=None)

    quick=quick_answer(msg.text,name)
    if quick:
        save_chat_turns(update.effective_chat.id,update.effective_user.id,msg.text,quick)
        sent=await msg.reply_text(quick,parse_mode=None)
        await auto_reaction(ctx.bot,detect_mood(msg.text),update.effective_chat.id,msg.message_id)
        return sent
    # Typing indicator is best-effort; its timeout must not block AI generation.
    try:
        await ctx.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
    except Exception:
        log.debug("Typing indicator unavailable; continuing chat response",exc_info=True)
    try:
        answer=await ai_reply(history,name)
    except Exception:
        log.exception("Sam chat handler failed while generating a reply")
        return await safe_reply_text(msg,"Abhi reply generate nahi ho paaya. Ek baar phir bhejna.",parse_mode=None)

    # The model may request one expressive sticker using a private marker.
    sticker_match=re.search(r"\[\[SAM_STICKER:(laugh|happy|wow|sad|excited|shy|wtf|care)\]\]\s*$",answer or "",re.I)
    sticker_kind=sticker_match.group(1).lower() if sticker_match else None
    if sticker_match:
        answer=answer[:sticker_match.start()].rstrip()
    answer=answer or "Haan, sun rahi hoon."
    save_chat_turns(update.effective_chat.id,update.effective_user.id,msg.text,answer)
    sent=await safe_reply_text(msg,answer[:4000],parse_mode=None)
    if sticker_kind:
        await conversation_sticker(ctx.bot,sticker_kind,update.effective_chat.id,sent.message_id)
    mood=detect_mood(msg.text)
    await auto_reaction(ctx.bot,mood,update.effective_chat.id,msg.message_id)
    return sent

async def voice_chat_reply(update,ctx):
    msg=update.effective_message
    voice=msg.voice if msg else None
    if not voice:
        return
    # In groups, only process voice notes clearly addressed to Sam.
    if update.effective_chat.type != "private":
        caption=(msg.caption or "").lower()
        replied_to_bot=bool(msg.reply_to_message and msg.reply_to_message.from_user
                            and msg.reply_to_message.from_user.id==ctx.bot.id)
        mentions_sam=bool(re.search(r"(?<![\w])sam(?![\w])",caption,re.I))
        username_mention=bool(BOT_USERNAME and f"@{BOT_USERNAME}".lower() in caption)
        if not (replied_to_bot or mentions_sam or username_mention):
            return
    if voice.file_size and voice.file_size > 20 * 1024 * 1024:
        return await msg.reply_text("The voice message is too large. Please send a file smaller than 20 MB.")
    try:
        tg_file=await ctx.bot.get_file(voice.file_id)
        audio_bytes=bytes(await tg_file.download_as_bytearray())
        client=await get_groq_http_client()
        response=await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization":f"Bearer {KEY}"},
            data={"model":"whisper-large-v3-turbo","response_format":"json"},
            files={"file":("voice.ogg",audio_bytes,"audio/ogg")},
            timeout=60,
        )
        response.raise_for_status()
        transcript=(response.json().get("text") or "").strip()
        if not transcript:
            return await msg.reply_text("The voice message could not be transcribed clearly. Please try sending it again.")
    except Exception:
        log.exception("Voice transcription failed")
        return await msg.reply_text("Voice processing is temporarily unavailable. Please try again shortly.")
    touch(update.effective_user)
    name=display_name(update.effective_user)
    history=load_chat_history(update.effective_chat.id,update.effective_user.id)
    history.append({"role":"user","content":transcript[:3000]})
    try:
        try:
            await ctx.bot.send_chat_action(chat_id=update.effective_chat.id,action="typing")
        except Exception:
            log.debug("Voice typing indicator unavailable",exc_info=True)
        answer=await ai_reply(history,name)
    except Exception:
        log.exception("Voice chat reply failed")
        return await msg.reply_text("Your voice message was transcribed, but a response could not be generated. Please try again.")
    voice_sticker_match=re.search(r"\[\[SAM_STICKER:(laugh|happy|wow|sad|excited|shy|wtf|care)\]\]\s*$",answer or "",re.I)
    voice_sticker_kind=voice_sticker_match.group(1).lower() if voice_sticker_match else None
    if voice_sticker_match:
        answer=answer[:voice_sticker_match.start()].rstrip()
    save_chat_turns(update.effective_chat.id,update.effective_user.id,transcript,answer)
    await safe_reply_text(msg,f"🎧 <b>Maine suna:</b> {html.escape(transcript[:1200])}\n\n{html.escape(answer[:2500])}",parse_mode="HTML")
    if voice_sticker_kind:
        await conversation_sticker(ctx.bot,voice_sticker_kind,update.effective_chat.id,msg.message_id)

async def sticker_reply(update,ctx):
    msg=update.message; st=msg.sticker if msg else None
    if not st or not st.set_name or (msg.from_user and msg.from_user.is_bot): return
    if update.effective_chat.type!="private":
        rt=msg.reply_to_message
        if not (rt and rt.from_user and rt.from_user.id==ctx.bot.id): return
    cid,now=update.effective_chat.id,time.time()
    if now-LAST_STICKER.get(cid,0)<3: return
    LAST_STICKER[cid]=now
    try:
        if st.set_name not in STICKER_SETS:
            s=await ctx.bot.get_sticker_set(st.set_name); STICKER_SETS[st.set_name]=[x.file_id for x in s.stickers]
        await ctx.bot.send_sticker(cid,random.choice(STICKER_SETS[st.set_name]),reply_to_message_id=msg.message_id)
    except Exception: log.exception("Sticker reply failed")


JOIN_LEAVE_BG_B64 = "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABcQERQRDhcUEhQaGBcbIjklIh8fIkYyNSk5UkhXVVFIUE5bZoNvW2F8Yk5QcptzfIeLkpSSWG2grJ+OqoOPko3/2wBDARgaGiIeIkMlJUONXlBejY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY2NjY3/wAARCABQAQADASIAAhEBAxEB/8QAGQABAQEBAQEAAAAAAAAAAAAAAQACAwG/8QAIxABAQEAAgEEAgMBAAAAAAAAAAECAxExEiEyQSJRE4GRcf/EABcBAQEBAQAAAAAAAAAAAAAAAAABAgP/xAAZEQEBAQEBAQAAAAAAAAAAAAAAARECEkH/2gAMAwEAAhEDEQA/APpaDQw6gECig1rExZ+XlV3B6O+P1duX1272zP4TuzS5dXOPTnPU/Yk6rzggdQkhQkhUkgSSBEICQhCQRC0yYI1DAYjJhEIy0c+YzGs+YM1mggVVlqsjUSz1dfl4FFVXfOprfU8SOd5bnvNnf0592eL0yJOIgQOgSAqSQqSQJJAkkBQMEJBEJDG+bPHrM1L1fv6EdYYIxvWresX3GXYsY13Pfz9txEpaz5jMaz8p/wBGKykhWQaBqAU0UUVlqhWgy1WRUCBUkhUkgSSBJIEYDBCoiIR6JqXsxddkSuGd6zy+jMvTWNb13qZt7vs3xzvd1/ixfTy3P1VXVwZ5Jda5dT38SfT0Mxplzt0xrPyjLWflBmiggBWWqyNAU0UUAiq0Ky0yKgQKklPIq6vXfS6t8R6F4XGPTzo6veqEbSSBGAiEgiEiGCLM6v8AS9Hd7++yRloxlqIhaz5jLWfMGaAQAoHLv+PjuurevqM8fJnlxNZ/z9DWfTRVvXpjGbqe2v6qq0KRRoAgUUGgVJIVvG+va+Fvk79p4YRrPmJJI0kkoUiIiCITAUQwwQwZLUZaglMaz5jLWflBmv/Z"

def render_member_event_card(member, group_name, joined, custom_welcome, avatar_bytes):
    from PIL import Image, ImageDraw, ImageOps, ImageFilter
    import math
    W, H = 1536, 512
    # Distinct premium palettes for arrivals and departures; deliberately no text.
    base = (19, 20, 48) if joined else (17, 27, 43)
    accent = (255, 126, 190) if joined else (105, 190, 235)
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(H):
        for x in range(W):
            t = (x / W) * 0.62 + (y / H) * 0.38
            px[x,y] = (int(base[0] + 15*t), int(base[1] + 10*t), int(base[2] + 22*t))
    background = im.convert("RGBA")
    # Soft light blooms and elegant bokeh.
    glow = Image.new("RGBA", (W,H), (0,0,0,0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-250,-250,600,600), fill=(*accent,58))
    gd.ellipse((950,-260,1780,560), fill=(118,105,255,48))
    gd.ellipse((470,100,1080,700), fill=(*accent,22))
    background = Image.alpha_composite(background, glow.filter(ImageFilter.GaussianBlur(95)))
    d = ImageDraw.Draw(background)
    # Architectural framing, not a text banner.
    d.rounded_rectangle((22,22,W-22,H-22), radius=48, outline=(*accent,145), width=3)
    d.rounded_rectangle((40,40,W-40,H-40), radius=38, outline=(255,255,255,28), width=2)
    for x,y,r in [(145,115,5),(270,365,3),(1285,120,4),(1390,365,5),(1080,80,3),(460,430,4)]:
        d.ellipse((x-r,y-r,x+r,y+r), fill=(*accent,150))
    # Decorative orbit arcs around the centered profile picture.
    cx, cy, radius = W//2, H//2, 198
    d.ellipse((cx-radius-34,cy-radius-34,cx+radius+34,cy+radius+34), outline=(*accent,95), width=3)
    d.arc((cx-radius-52,cy-radius-52,cx+radius+52,cy+radius+52), 205, 335, fill=(255,255,255,115), width=4)
    d.arc((cx-radius-52,cy-radius-52,cx+radius+52,cy+radius+52), 25, 155, fill=(*accent,180), width=4)
    avatar = None
    if avatar_bytes:
        try:
            avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGB")
            avatar = ImageOps.fit(avatar, (radius*2,radius*2), centering=(0.5,0.35))
        except Exception:
            avatar = None
    if avatar is None:
        avatar = Image.new("RGB",(radius*2,radius*2),(38,43,78))
        ad = ImageDraw.Draw(avatar)
        ad.ellipse((radius-55,radius-105,radius+55,radius+5), fill=(*accent,))
        ad.rounded_rectangle((radius-105,radius+12,radius+105,radius+210), radius=75, fill=(*accent,))
    # Multi-ring avatar frame with soft shadow.
    mask = Image.new("L",(radius*2,radius*2),0)
    ImageDraw.Draw(mask).ellipse((0,0,radius*2-1,radius*2-1),fill=255)
    shadow = Image.new("RGBA",(radius*2+90,radius*2+90),(0,0,0,0))
    ImageDraw.Draw(shadow).ellipse((12,12,radius*2+78,radius*2+78),fill=(0,0,0,125))
    shadow = shadow.filter(ImageFilter.GaussianBlur(18))
    background.alpha_composite(shadow,(cx-radius-45,cy-radius-35))
    frame = Image.new("RGBA",(radius*2+32,radius*2+32),(0,0,0,0))
    fd = ImageDraw.Draw(frame)
    fd.ellipse((0,0,radius*2+31,radius*2+31), fill=(245,247,255,255))
    fd.ellipse((5,5,radius*2+26,radius*2+26), fill=(*accent,255))
    frame.paste(avatar,(16,16),mask)
    background.alpha_composite(frame,(cx-radius-16,cy-radius-16))
    # Small polished glints on the orbit.
    d = ImageDraw.Draw(background)
    d.ellipse((cx-radius-42,cy-12,cx-radius-24,cy+6), fill=(255,255,255,220))
    d.ellipse((cx+radius+24,cy+6,cx+radius+42,cy+24), fill=(*accent,230))
    return background.convert("RGB")

async def bot_membership_changed(update, ctx):
    """Register a group as soon as Sam is added; stop targeting it when removed."""
    change = update.my_chat_member
    chat = update.effective_chat
    if not change or not chat or chat.type not in ("group", "supergroup"):
        return

    old_status = change.old_chat_member.status
    new_status = change.new_chat_member.status
    active_statuses = {"member", "administrator", "creator"}

    if new_status in active_statuses and old_status in {"left", "kicked"}:
        remember_active_group(chat)
        log.info("Automatically registered group %s (%s) after bot was added", chat.id, chat.title or "")
    elif new_status in {"left", "kicked"} and old_status not in {"left", "kicked"}:
        with conn() as c:
            c.execute("DELETE FROM active_groups WHERE chat_id=?", (chat.id,))
            c.execute("DELETE FROM number_games WHERE chat_id=?", (chat.id,))
            c.execute("DELETE FROM group_settings WHERE chat_id=? AND setting_key='number_game_bucket'", (chat.id,))
        log.info("Stopped automatic number-game announcements for group %s after bot removal", chat.id)


async def member_left(update, ctx):
    change=update.chat_member
    if not change: return
    old_status=change.old_chat_member.status
    new_status=change.new_chat_member.status
    member=change.new_chat_member.user
    chat=update.effective_chat
    joined=old_status in ("left","kicked") and new_status in ("member","administrator","creator")
    left=new_status in ("left","kicked") and old_status not in ("left","kicked")
    if not joined and not left: return
    if left:
        try:
            forget_group_user(chat.id, member.id)
            log.info("Removed departed group member from cache chat_id=%s user_id=%s", chat.id, member.id)
        except Exception:
            log.exception("Could not remove departed member from group cache")
    else:
        # Join events are authoritative: make the user eligible immediately.
        try:
            username=(member.username or "").lower() or None
            with conn() as c:
                c.execute("""INSERT INTO group_members(chat_id,user_id,display_name,username)
                    VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET
                    display_name=excluded.display_name,username=excluded.username""",
                    (chat.id,member.id,member.first_name or "Member",username))
                if username:
                    c.execute("""INSERT INTO group_usernames(chat_id,username,user_id,display_name)
                        VALUES(?,?,?,?) ON CONFLICT(chat_id,username) DO UPDATE SET
                        user_id=excluded.user_id,display_name=excluded.display_name""",
                        (chat.id,username,member.id,member.first_name or "Member"))
        except Exception:
            log.exception("Could not cache newly joined group member")
    custom_welcome=group_state(chat.id,"welcome") if joined else None
    welcome_text=(custom_welcome or "Glad to have you here!").replace("{name}", member.full_name or member.first_name or "there") if joined else "Thanks for being part of the group!"
    avatar_bytes=None
    try:
        photos=await ctx.bot.get_user_profile_photos(member.id,limit=1)
        if photos.total_count and photos.photos and photos.photos[0]:
            file=await ctx.bot.get_file(photos.photos[0][-1].file_id)
            avatar_bytes=bytes(await file.download_as_bytearray())
    except Exception:
        log.info("Could not fetch member profile photo for join/leave card",exc_info=True)
    try:
        card=render_member_event_card(member,chat.title or "Group",joined,custom_welcome,avatar_bytes)
        output=io.BytesIO()
        card.save(output,format="JPEG",quality=90,optimize=True)
        output.seek(0)
        output.name="member_welcome.jpg" if joined else "member_left.jpg"
        welcome_caption=small_caps_html(
            f"💗 <b>{'WELCOME TO THE GROUP' if joined else 'GOODBYE, TAKE CARE!'}</b>\n"
            f"Name: {html.escape(member.full_name or 'Unknown member')}\n"
            f"Username: {html.escape('@'+member.username if member.username else 'Not set')}\n"
            f"User ID: <code>{member.id}</code>\n"
            f"Group: {html.escape(chat.title or 'Group')}\n"
            f"{html.escape(welcome_text)}"
        )
        await ctx.bot.send_photo(chat_id=chat.id,photo=output,caption=welcome_caption,parse_mode="HTML")
    except Exception as exc:
        # A missing chat cannot be recovered by retrying another image.
        if isinstance(exc, BadRequest) and "chat not found" in str(exc).lower():
            log.info("Skipping member event card because group %s is unavailable", chat.id)
            return
        log.exception("Could not render or send member event card")
        # Avoid sending a second, visually inconsistent placeholder card.
        # If rendering/sending fails, preserve the welcome information as text.
        try:
            fallback_text = (
                f"<b>{'WELCOME ABOARD' if joined else 'UNTIL NEXT TIME'}</b>\\n"
                f"<b>{html.escape(member.full_name or 'Unknown member')}</b>\\n"
                f"{html.escape('@' + member.username if member.username else 'Telegram member')}\\n"
                f"Group: {html.escape(chat.title or 'Group')}\\n"
                f"{html.escape(welcome_text)}"
            )
            await ctx.bot.send_message(chat_id=chat.id, text=fallback_text, parse_mode="HTML")
        except Exception:
            log.exception("Could not send member event text fallback")

def pick_image(m):
    if not m: return None
    if m.photo: return m.photo[-1].file_id,"image/jpeg"
    if m.sticker:
        st=m.sticker; thumb=getattr(st,"thumbnail",None) or getattr(st,"thumb",None)
        return (thumb.file_id,"image/webp") if (st.is_animated or st.is_video) and thumb else (st.file_id,"image/webp")
    d=m.document
    if d and (d.mime_type or "").startswith("image/"): return d.file_id,d.mime_type
    return None

async def vision_ask(raw,mime):
    if not KEY: raise RuntimeError("GROQ_API_KEY missing")
    client=await get_groq_http_client()
    response=await client.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization":f"Bearer {KEY}"},
        json={"model":VISION_MODEL,"max_tokens":100,"temperature":.2,"messages":[{"role":"user","content":[
            {"type":"text","text":"Identify the fictional character in this image. Recognize characters from anime, manga, games and other published franchises even when shown in fanart, 3D renders, AI art, alternate outfits, unusual poses or stylized edits. Do not assume an image is an original character merely because its art style is 3D or contains garbled text/logos. Use character-specific visual clues and franchise knowledge. Example reference: Sunday is a character from Honkai: Star Rail; identify him as Sunday — Honkai: Star Rail when the visual evidence matches. Output ONLY two lines in this exact format: NAME: [character name]\\nANIME: [anime, manga, or game title]. Keep it brief. If you cannot confidently identify the character or series, output exactly: UNKNOWN. Do not include explanations, visual analysis, art-style commentary, comparisons, or guesses presented as facts. If the image shows a real person, output UNKNOWN; do not identify real people."},
            {"type":"image_url","image_url":{"url":f"data:{mime};base64,{base64.b64encode(raw).decode()}"}}
        ]}]},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()["choices"][0]["message"].get("content","").strip()

async def waifu(update,ctx):
    touch(update.effective_user); msg=update.message
    found=pick_image(msg) or pick_image(msg.reply_to_message)
    target_msg=msg if pick_image(msg) else (msg.reply_to_message or msg)
    if not found: return await msg.reply_text(small_caps_html("Send an image or sticker, or reply to one and use /waifu."))
    wait=await msg.reply_text(small_caps_html("Analyzing the image…"))
    try:
        f=await ctx.bot.get_file(found[0]); raw=bytes(await f.download_as_bytearray()); mime=found[1]
        try:
            from PIL import Image
            im=Image.open(io.BytesIO(raw)).convert("RGB"); buf=io.BytesIO(); im.save(buf,"JPEG",quality=88)
            raw,mime=buf.getvalue(),"image/jpeg"
        except Exception: pass
        answer=await vision_ask(raw,mime)
    except Exception:
        log.exception("Image analysis failed")
        try: await wait.delete()
        except Exception: pass
        return await msg.reply_text(small_caps_html("Image analysis failed. Please try again."))
    try: await wait.delete()
    except Exception: pass
    match = re.fullmatch(r"\s*NAME:\s*(.+?)\s*\nANIME:\s*(.+?)\s*", answer, flags=re.IGNORECASE | re.DOTALL)
    if match:
        character_name = html.escape(match.group(1).strip()[:120])
        anime_name = html.escape(match.group(2).strip()[:160])
        result = (
            "<blockquote>💖 <b>ɴᴀᴍᴇ</b> - " + character_name
            + "\n<b>ᴀɴɪᴍᴇ</b> - " + anime_name + "</blockquote>"
        )
    else:
        result = "<blockquote>💖 Character identify nahi ho raha.</blockquote>"
    await ctx.bot.send_message(update.effective_chat.id,result,parse_mode=ParseMode.HTML,reply_to_message_id=target_msg.message_id)



async def url_command(update, ctx):
    msg = update.effective_message
    if not msg:
        return

    # Works both when /url is sent as a reply to an image and
    # when /url is attached as a caption to an image message.
    source = msg.reply_to_message or msg
    image_file = None
    filename = "image.jpg"
    mime_type = "image/jpeg"

    if source.photo:
        image_file = source.photo[-1]
    elif source.document and (source.document.mime_type or "").startswith("image/"):
        image_file = source.document
        filename = source.document.file_name or filename
        mime_type = source.document.mime_type or mime_type

    if not image_file:
        return await msg.reply_text(
            small_caps_html("Kisi image par reply karke /url bhejo, ya image ke caption mein /url likho.")
        )
    if not image_file:
        return await msg.reply_text(small_caps_html("The replied-to message must contain an image."))
    api_key = os.getenv("FREEIMAGE_API_KEY", "").strip()
    if not api_key:
        log.error("FREEIMAGE_API_KEY is not configured")
        return await msg.reply_text(small_caps_html("Image hosting is not configured."))
    status = await msg.reply_text(small_caps_html("Uploading the image…"))
    try:
        telegram_file = await ctx.bot.get_file(image_file.file_id)
        image_bytes = bytes(await telegram_file.download_as_bytearray())
        if not image_bytes or len(image_bytes) > 15 * 1024 * 1024:
            raise ValueError("Image is empty or exceeds the 15 MB limit")
        async with httpx.AsyncClient(timeout=45) as client:
            response = await client.post(
                "https://freeimage.host/api/1/upload",
                data={"key": api_key},
                files={"source": (filename, image_bytes, mime_type)},
            )
            response.raise_for_status()
            payload = response.json()
        image_url = payload.get("image", {}).get("url")
        if payload.get("status_code") != 200 or not image_url:
            raise ValueError("Image host rejected the upload")
        await status.edit_text(
            small_caps_html("✅ IMAGE URL\n" + html.escape(image_url)),
            disable_web_page_preview=True,
        )
    except Exception:
        log.exception("Image URL upload failed")
        await status.edit_text(small_caps_html("❌ Image upload failed. Thodi der baad dobara try karo."))


async def add_friend(update, ctx):
    msg=update.message; target_user=target(update)
    if not target_user or target_user.is_bot or target_user.id==update.effective_user.id:
        return await msg.reply_text(small_caps_html("Reply to the user you want to add and use /addf tag_name."))
    if not ctx.args: return await msg.reply_text(small_caps_html("Usage: reply to a user’s message and use /addf jinu."))
    tag=" ".join(ctx.args).strip().lower()
    if len(tag)>32 or not re.fullmatch(r"[\w-]+",tag,re.UNICODE):
        return await msg.reply_text(small_caps_html("The tag must be a simple name between 1 and 32 characters."))
    owner=update.effective_user.id
    try:
        with conn() as c:
            c.execute("""INSERT INTO friends(owner_id,friend_id,tag,friend_name,username)
                VALUES(?,?,?,?,?) ON CONFLICT(owner_id,friend_id) DO UPDATE SET
                tag=excluded.tag,friend_name=excluded.friend_name,username=excluded.username""",
                (owner,target_user.id,tag,target_user.first_name or "Friend",target_user.username or ""))
    except Exception:
        return await msg.reply_text(small_caps_html("That tag is already assigned to another friend. Please choose a different tag."))
    await msg.reply_text(small_caps_html(f"✅ Added {mention(target_user)} to your friend list with the tag <b>{html.escape(tag)}</b>."),parse_mode="HTML")

async def tag_friends(update, ctx):
    if not ctx.args: return await update.message.reply_text(small_caps_html("Usage: /tag jinu archi or /tag all."))
    owner=update.effective_user.id
    with conn() as c:
        rows=c.execute("SELECT * FROM friends WHERE owner_id=? ORDER BY tag",(owner,)).fetchall()
    if not rows: return await update.message.reply_text(small_caps_html("Your friend list is empty. Reply to a member’s message and use /addf tag_name to add a friend."))
    wanted=[x.lower() for x in ctx.args]
    selected=rows if wanted==["all"] else [r for r in rows if r["tag"].lower() in wanted]
    if not selected: return await update.message.reply_text(small_caps_html("No friend was found with that tag."))
    if len(selected)>10: selected=selected[:10]
    parts=[]
    for r in selected:
        nm=html.escape(r["friend_name"] or r["tag"])
        prefix=f'<tg-emoji emoji-id="{r["emoji_id"]}">⭐</tg-emoji> ' if r["emoji_id"] else ""
        parts.append(prefix+f'<a href="tg://user?id={r["friend_id"]}">{nm}</a>')
    await update.message.reply_text(small_caps_html("👥 "+ " ".join(parts)),parse_mode="HTML")

async def change_friend_tag(update, ctx):
    t=target(update)
    if not t or not ctx.args: return await update.message.reply_text(small_caps_html("Reply to your friend’s message and use /ctag new_tag."))
    tag=" ".join(ctx.args).strip().lower()
    if len(tag)>32 or not re.fullmatch(r"[\w-]+",tag,re.UNICODE): return await update.message.reply_text(small_caps_html("The tag must be a simple name between 1 and 32 characters."))
    try:
        with conn() as c:
            cur=c.execute("UPDATE friends SET tag=?,friend_name=?,username=? WHERE owner_id=? AND friend_id=?",
                (tag,t.first_name or "Friend",t.username or "",update.effective_user.id,t.id))
            if cur.rowcount==0: return await update.message.reply_text(small_caps_html("This user is not in your friend list."))
    except Exception: return await update.message.reply_text(small_caps_html("That tag is already assigned to another friend."))
    await update.message.reply_text(small_caps_html(f"✅ The friend’s tag is now <b>{html.escape(tag)}</b>."),parse_mode="HTML")

async def delete_friend(update, ctx):
    t=target(update)
    if t:
        with conn() as c: cur=c.execute("DELETE FROM friends WHERE owner_id=? AND friend_id=?",(update.effective_user.id,t.id))
    elif ctx.args:
        with conn() as c: cur=c.execute("DELETE FROM friends WHERE owner_id=? AND tag=?",(update.effective_user.id," ".join(ctx.args).lower()))
    else: return await update.message.reply_text(small_caps_html("Reply to your friend’s message and use /delf, or use /delf tag_name."))
    await update.message.reply_text(small_caps_html("🗑️ The friend was removed from your list." if cur.rowcount else "No matching friend was found."))

async def all_friends(update, ctx):
    with conn() as c: rows=c.execute("SELECT tag,friend_name,username FROM friends WHERE owner_id=? ORDER BY tag",(update.effective_user.id,)).fetchall()
    if not rows: return await update.message.reply_text(small_caps_html("Your friend list is currently empty."))
    lines=[f"• <b>{html.escape(r['tag'])}</b> — {html.escape(r['friend_name'] or 'Friend')}"+(f" (@{html.escape(r['username'])})" if r['username'] else "") for r in rows[:50]]
    await update.message.reply_text(small_caps_html("👥 <b>Your friends</b> ("+str(len(rows))+")\n"+"\n".join(lines)),parse_mode="HTML")

async def friend_count(update, ctx):
    with conn() as c: n=c.execute("SELECT COUNT(*) AS n FROM friends WHERE owner_id=?",(update.effective_user.id,)).fetchone()["n"]
    await update.message.reply_text(small_caps_html(f"👥 You have {n} saved friend(s)."))

async def friends_help(update, ctx):
    await update.message.reply_text(small_caps_html(
        "👥 FRIEND COMMANDS\n"
        "• Reply to a user and use /addf tag_name to add a friend.\n"
        "• /tag jinu archi — mention selected saved friends.\n"
        "• /tag all or /t all — mention saved friends (maximum 10).\n"
        "• Reply and use /ctag new_tag to change a friend’s tag.\n"
        "• Reply and use /delf, or use /delf tag_name, to remove a friend.\n"
        "• /allf — list saved friends; /friend — show the friend count.\n"
        "• Reply to a friend and use /setemoji with a premium custom emoji to save it with their tag."
    ))

async def set_friend_emoji(update, ctx):
    t=target(update)
    if not t: return await update.message.reply_text(small_caps_html("Reply to your friend’s message and include a premium custom emoji with /setemoji."))
    entities=update.message.entities or []
    eid=next((e.custom_emoji_id for e in entities if e.type==MessageEntity.CUSTOM_EMOJI and e.custom_emoji_id),None)
    if not eid: return await update.message.reply_text(small_caps_html("Include a Telegram Premium custom emoji in the command text, for example: /setemoji ⭐."))
    with conn() as c:
        cur=c.execute("UPDATE friends SET emoji_id=? WHERE owner_id=? AND friend_id=?",(eid,update.effective_user.id,t.id))
    if not cur.rowcount: return await update.message.reply_text(small_caps_html("Add this user to your friend list with /addf first."))
    await update.message.reply_text(small_caps_html("✅ The premium emoji was saved with this friend’s tag."))

async def admin_list(update, ctx):
    chat = update.effective_chat
    msg = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        return await msg.reply_text(small_caps_html("Use this command in a group."))
    try:
        admins = await ctx.bot.get_chat_administrators(chat.id)
    except Exception:
        log.exception("Unable to retrieve administrators for chat %s", chat.id)
        return await msg.reply_text(small_caps_html("Unable to retrieve the group administrator list. Please try again shortly."))

    rows = []
    for index, admin in enumerate(admins, 1):
        role = "Owner" if admin.status == "creator" else "Administrator"
        name = getattr(admin.user, "full_name", None) or getattr(admin.user, "first_name", None) or "Unknown"
        rows.append((f"Admin {index}", f"{name} · {role} · ID {admin.user.id}"))
    report = professional_report(
        "GROUP ADMINISTRATORS",
        [("Verified admin list", rows or [("Status", "No administrators returned")])],
        f"Telegram returned {len(admins)} administrator record(s) for this group.",
    )
    await msg.reply_text(small_caps_html(report), parse_mode=ParseMode.HTML)


async def report_admins(update, ctx):
    msg = update.effective_message
    chat = update.effective_chat
    reported = target(update)
    if not chat or chat.type not in ("group", "supergroup"):
        return await msg.reply_text(small_caps_html("Use this command in a group."))
    if not msg.reply_to_message or not reported:
        return await msg.reply_text(small_caps_html("Reply to the member's message, then use /report."))
    try:
        admins = await ctx.bot.get_chat_administrators(chat.id)
    except Exception:
        log.exception("Unable to retrieve administrators for report in chat %s", chat.id)
        return await msg.reply_text(small_caps_html("Unable to retrieve the administrator list. Please try again shortly."))

    reporter = update.effective_user
    source_message = msg.reply_to_message
    source_link = "Unavailable for this group type"
    if chat.type == "supergroup":
        source_link = f"https://t.me/c/{str(chat.id)[4:]}/{source_message.message_id}"

    report = professional_report(
        "GROUP MEMBER REPORT",
        [("Report details", [
            ("Group", chat.title or "Group"),
            ("Reported member", getattr(reported, "full_name", None) or reported.first_name or "Member"),
            ("Reported user ID", reported.id),
            ("Reported by", getattr(reporter, "full_name", None) or reporter.first_name or "Member"),
            ("Reporter user ID", reporter.id),
            ("Message reference", source_link),
        ])],
        "This report was submitted by a group member for administrator review.",
    )

    sent = 0
    failed = 0
    for admin in admins:
        if admin.user.is_bot:
            continue
        try:
            await ctx.bot.send_message(
                admin.user.id,
                small_caps_html(report),
                parse_mode=ParseMode.HTML,
                disable_notification=True,
                disable_web_page_preview=True,
            )
            sent += 1
        except Exception:
            failed += 1
            log.info("Could not deliver group report to admin %s", admin.user.id, exc_info=True)

    status = "Delivered" if sent and not failed else "Partially delivered" if sent else "Not delivered"
    result = professional_report(
        "REPORT DELIVERY STATUS",
        [("Delivery summary", [
            ("Status", status),
            ("Administrators notified", sent),
            ("Delivery failures", failed),
        ])],
        "Administrators may need to start Sam in a private chat to receive direct reports.",
    )
    await msg.reply_text(small_caps_html(result), parse_mode=ParseMode.HTML)



# Persistent group-management data (Vercel instances are stateless).
def group_state(chat_id, key, value=None, write=False):
    with conn() as c:
        if write:
            c.execute("""INSERT INTO group_settings(chat_id,setting_key,setting_value)
                VALUES(?,?,?) ON CONFLICT(chat_id,setting_key) DO UPDATE SET
                setting_value=excluded.setting_value""", (chat_id,key,str(value)))
            return value
        row=c.execute("SELECT setting_value FROM group_settings WHERE chat_id=? AND setting_key=?",(chat_id,key)).fetchone()
        return row["setting_value"] if row else None

async def group_admin(update, ctx, require_bot_admin=False):
    chat=update.effective_chat; msg=update.effective_message
    if not is_group_chat(chat):
        if msg: await msg.reply_text(small_caps_html("⛔ <b>GROUP ONLY</b>\nThis command can only be used in groups."))
        return False
    try:
        is_bot_owner=update.effective_user.id in OWNER_IDS
        if not is_bot_owner:
            member=await ctx.bot.get_chat_member(chat.id,update.effective_user.id)
            if not is_admin_status(member.status):
                await msg.reply_text(small_caps_html("⛔ <b>ACCESS DENIED</b>\nThis command is restricted to group administrators."),parse_mode="HTML")
                return False
        if require_bot_admin:
            bot_member=await ctx.bot.get_chat_member(chat.id,ctx.bot.id)
            if not is_admin_status(bot_member.status):
                await msg.reply_text(small_caps_html("⛔ <b>BOT PERMISSION REQUIRED</b>\nSam must be a group administrator."),parse_mode="HTML")
                return False
    except Exception:
        await msg.reply_text(small_caps_html("⚠️ <b>PERMISSION CHECK FAILED</b>\nTelegram could not verify permissions."),parse_mode="HTML")
        return False
    return True

def replied_user(update):
    m=update.effective_message
    return m.reply_to_message.from_user if m and m.reply_to_message else None

PROTECTED_MODERATION_REPLIES = {
    "ban": "This account is protected and cannot be banned.",
    "kick": "This account is protected and cannot be removed.",
    "unban": "This account is protected from moderation actions.",
    "mute": "This account is protected and cannot be muted.",
    "unmute": "𝐁𝐀𝐁𝐘 𝐘𝐎𝐔’𝐑𝐄 𝐂𝐔𝐓𝐄 👀",
    "warn": "This account is protected and cannot receive warnings.",
}

def protected_moderation_reply(command):
    return PROTECTED_MODERATION_REPLIES.get(command, PROTECTED_MODERATION_REPLIES["warn"])

def moderation_reason(update, ctx, command):
    args=list(ctx.args or [])
    has_reply=bool(update.effective_message and update.effective_message.reply_to_message)
    if has_reply:
        if command=="mute" and args and args[0].isdigit():
            args=args[1:]
    elif args:
        args=args[1:]  # first argument identifies the target
        if command=="mute" and args and args[0].isdigit():
            args=args[1:]  # mute duration is not the reason
    return " ".join(args).strip()

def moderation_reason_line(reason):
    return f"\n📝 <b>Reason:</b> {html.escape(reason)}" if reason else ""

def is_protected_moderation_target(user_id, bot_id=None):
    return user_id in OWNER_IDS or (bot_id is not None and user_id == bot_id)

COUPLE_LAST_PAIRS = {}

COUPLE_CAPTIONS = [
    "The group chat did not see this coming.",
    "Chemistry detected. Evidence still pending.",
    "One sends paragraphs, the other replies with 'hmm'.",
    "Unexpected duo unlocked. Let's see what happens.",
    "Somehow, these two fit the same puzzle.",
    "Green flag energy... for now.",
    "The group admins may need to investigate this pairing.",
    "Plot twist: this match actually has potential.",
    "A legendary duo or a legendary argument? Time will tell."
]

def safe_name(value, fallback="Member"):
    """Preserve the exact Unicode display name; remove only invalid controls."""
    raw = str(value or "").strip()
    cleaned = "".join(
        char for char in raw
        if unicodedata.category(char) not in {"Cc", "Cs"}
    )
    return cleaned or fallback


def _couple_visual_name(value, font, max_width=420):
    """Return a readable, bounded bitmap label without changing the Telegram name."""
    raw = str(value or "").strip()
    normalized = unicodedata.normalize("NFKC", raw)
    visible = []
    missing_signatures = set()
    for sentinel in ("\U0010FFFF", "\u0378", "\uFFFF"):
        try:
            mask = font.getmask(sentinel)
            signature = (getattr(mask, "size", None), bytes(mask))
            if signature[1]:
                missing_signatures.add(signature)
        except Exception:
            continue

    for char in normalized:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs", "Cf", "Mn", "Me"}:
            continue
        try:
            mask = font.getmask(char)
            signature = (getattr(mask, "size", None), bytes(mask))
        except Exception:
            signature = (None, b"")
        if not signature[1] or signature in missing_signatures:
            # A few small-cap Latin letters do not have compatibility mappings.
            # Map only their visual bitmap form; keep the original Telegram name.
            unicode_name = unicodedata.name(char, "")
            match = re.fullmatch(r"LATIN LETTER SMALL CAPITAL ([A-Z])", unicode_name)
            replacement_char = match.group(1) if match else ""
            if replacement_char:
                try:
                    replacement_mask = font.getmask(replacement_char)
                    replacement_signature = (
                        getattr(replacement_mask, "size", None), bytes(replacement_mask)
                    )
                    if replacement_signature[1] and replacement_signature not in missing_signatures:
                        visible.append(replacement_char)
                except Exception:
                    pass
            continue
        visible.append(char)
    text = "".join(visible).strip()
    if not text:
        text = "Member"
    # Keep labels legible and inside the card even for unusually long names.
    while text and font.getlength(text) > max_width:
        text = text[:-2].rstrip() + "…" if len(text) > 2 else "…"
    if text.endswith("…") and font.getlength(text) > max_width:
        text = "Member"
    return text


def build_couple_card(first_name, second_name, first_photo, second_photo, percent, caption):
    """Render a wordless neon couple thumbnail; only the two live avatars vary."""
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    import io, math, random

    W, H = 1280, 960
    # Fast Pillow gradient: 960 scanlines + resize instead of 1.2M Python pixel writes.
    strip = Image.new("RGB", (1, H))
    strip_px = strip.load()
    for y in range(H):
        dy = (y - H * 0.48) / (H * 0.78)
        glow = max(0.0, 1.0 - abs(dy))
        horizon = max(0.0, 1.0 - abs(y - H * 0.78) / (H * 0.38))
        strip_px[0, y] = (
            int(3 + 15 * glow + 8 * horizon),
            int(2 + 3 * glow),
            int(12 + 28 * glow + 12 * horizon),
        )
    canvas = strip.resize((W, H), Image.Resampling.BICUBIC).convert("RGBA")
    glow_layer=Image.new("RGBA",(W,H),(0,0,0,0))
    gd=ImageDraw.Draw(glow_layer)
    gd.ellipse((230,210,1050,850),fill=(155,20,255,24))
    gd.ellipse((400,650,880,1100),fill=(255,20,160,30))
    glow_layer=glow_layer.filter(ImageFilter.GaussianBlur(100))
    canvas=Image.alpha_composite(canvas,glow_layer)

    # Star field and drifting petals; no lettering or numeric marks.
    d=ImageDraw.Draw(canvas)
    rng=random.Random(20261215)
    for _ in range(150):
        x=rng.randrange(W); y=rng.randrange(H)
        r=rng.choice((1,1,2,3))
        color=rng.choice(((255,160,245,180),(190,150,255,170),(255,90,205,150),(255,255,255,130)))
        d.ellipse((x-r,y-r,x+r,y+r),fill=color)
    for _ in range(28):
        x=rng.randrange(W); y=rng.randrange(H); r=rng.randrange(5,13)
        d.ellipse((x-r,y-r*1.8,x+r,y+r*1.8),fill=(255,35,175,100))

    # Floral silhouettes frame the edges without crowding the avatars.
    for cx,cy,scale in [(35,35,1.0),(1240,25,1.0),(25,900,1.15),(1250,900,1.1),(180,80,.65),(1100,90,.7)]:
        for a in range(5):
            ang=2*math.pi*a/5
            ox=math.cos(ang)*22*scale; oy=math.sin(ang)*22*scale
            d.ellipse((cx+ox-13*scale,cy+oy-19*scale,cx+ox+13*scale,cy+oy+19*scale),fill=(210,35,155,125))
        d.ellipse((cx-9*scale,cy-9*scale,cx+9*scale,cy+9*scale),fill=(255,170,235,220))

    # Avatar portraits in two luminous circular frames.
    centers=[(330,390),(950,390)]
    for idx,(center,raw) in enumerate(zip(centers,(first_photo,second_photo))):
        cx,cy=center
        frame_glow=Image.new("RGBA",(W,H),(0,0,0,0))
        fd=ImageDraw.Draw(frame_glow)
        color=(130,105,255,255) if idx==0 else (255,55,190,255)
        fd.ellipse((cx-190,cy-190,cx+190,cy+190),outline=color,width=18)
        frame_glow=frame_glow.filter(ImageFilter.GaussianBlur(22))
        canvas=Image.alpha_composite(canvas,frame_glow)
        avatar_size=330
        avatar=Image.new("RGB",(avatar_size,avatar_size),(18,10,32))
        if raw:
            try:
                source=Image.open(io.BytesIO(raw)).convert("RGB")
                avatar=ImageOps.fit(source,(avatar_size,avatar_size),method=Image.Resampling.LANCZOS,centering=(0.5,0.42))
            except Exception:
                # A Telegram file can exist but still be undecodable; use the same
                # polished fallback as a missing/private profile photo.
                raw = None
        if not raw:
            ad=ImageDraw.Draw(avatar)
            for y in range(avatar_size):
                t=y/max(1,avatar_size-1)
                shade=(int(30-12*t),int(18-8*t),int(48-18*t))
                ad.line((0,y,avatar_size,y),fill=shade)
            ad.ellipse((100,48,230,178),fill=(105,70,145))
            ad.ellipse((55,165,275,390),fill=(65,42,105))
            ad.ellipse((90,35,240,185),outline=(220,175,255),width=5)
        mask=Image.new("L",(avatar_size,avatar_size),0)
        ImageDraw.Draw(mask).ellipse((0,0,avatar_size-1,avatar_size-1),fill=255)
        canvas.paste(avatar,(cx-avatar_size//2,cy-avatar_size//2),mask)
        d=ImageDraw.Draw(canvas)
        d.ellipse((cx-174,cy-174,cx+174,cy+174),outline=(255,255,255,245),width=5)
        d.ellipse((cx-190,cy-190,cx+190,cy+190),outline=color,width=8)

        # Crown ornament above each avatar, built from vector shapes.
        crown_y=cy-218
        d.line((cx-88,crown_y+45,cx+88,crown_y+45),fill=(255,205,250,255),width=7)
        pts=[(cx-88,crown_y+43),(cx-75,crown_y-20),(cx-28,crown_y+15),(cx,crown_y-48),(cx+30,crown_y+15),(cx+76,crown_y-20),(cx+88,crown_y+43)]
        d.line(pts,fill=color,width=8,joint="curve")
        for qx,qy in pts[1:-1]:
            d.ellipse((qx-7,qy-7,qx+7,qy+7),fill=(255,235,255,255))

    # Glowing heart connection between the two profile rings.
    heart=Image.new("RGBA",(W,H),(0,0,0,0))
    hd=ImageDraw.Draw(heart)
    path=[(545,390),(565,350),(600,350),(640,395),(680,350),(715,350),(735,390),(640,485),(545,390)]
    hd.line(path,fill=(255,35,190,255),width=14,joint="curve")
    heart=heart.filter(ImageFilter.GaussianBlur(18))
    canvas=Image.alpha_composite(canvas,heart)
    d=ImageDraw.Draw(canvas)
    d.line(path,fill=(255,145,235,255),width=7,joint="curve")
    d.line((500,415,550,415),fill=(255,80,205,230),width=5)
    d.line((730,415,780,415),fill=(255,80,205,230),width=5)

    # Moonlit couple silhouette at the bottom, purely decorative.
    moon=Image.new("RGBA",(W,H),(0,0,0,0))
    md=ImageDraw.Draw(moon)
    md.ellipse((520,650,760,890),fill=(245,115,255,125))
    moon=moon.filter(ImageFilter.GaussianBlur(35))
    canvas=Image.alpha_composite(canvas,moon)
    d=ImageDraw.Draw(canvas)
    d.ellipse((545,675,735,865),fill=(235,170,255,65),outline=(255,190,255,110),width=3)
    d.ellipse((590,760,675,845),fill=(9,5,20,255))
    d.ellipse((650,745,720,830),fill=(9,5,20,255))
    d.ellipse((604,728,662,790),fill=(9,5,20,255))
    d.ellipse((663,713,713,770),fill=(9,5,20,255))
    d.polygon([(545,960),(555,845),(610,800),(660,820),(710,800),(765,845),(785,960)],fill=(8,5,18,255))
    d.ellipse((0,920,1280,1080),fill=(6,3,15,255))
    # Final neon border. Intentionally no text anywhere on the image.
    d=ImageDraw.Draw(canvas)
    d.rounded_rectangle((12,12,W-12,H-12),radius=34,outline=(180,75,255,100),width=3)
    return canvas.convert("RGB")

async def fetch_couple_profile_photo(bot, user_id):
    """Fetch the largest current Telegram profile photo; missing photos are a normal fallback."""
    try:
        profile = await bot.get_user_profile_photos(user_id, limit=1)
        if not profile or not profile.total_count or not profile.photos:
            return None
        sizes = profile.photos[0]
        if not sizes:
            return None
        photo = sizes[-1]
        tg_file = await bot.get_file(photo.file_id)
        data = bytes(await tg_file.download_as_bytearray())
        return data or None
    except Exception:
        log.info("Could not fetch couple profile photo for user %s", user_id, exc_info=True)
        return None


async def couple(update,ctx):
    msg=update.effective_message
    chat=update.effective_chat
    actor=update.effective_user
    log.info(
        "SAM command received name=couples update_id=%s chat_id=%s message_id=%s user_id=%s",
        getattr(update, "update_id", None), getattr(chat, "id", None),
        getattr(msg, "message_id", None), getattr(actor, "id", None),
    )
    if not msg or not chat or chat.type not in ("group","supergroup"):
        if msg:
            await msg.reply_text(small_caps_html("💡 <b>GROUP GAME</b>\nUse /couples inside a group to match two random members."),parse_mode="HTML")
        return
    if actor and not actor.is_bot:
        with conn() as c:
            c.execute("""INSERT INTO group_members(chat_id,user_id,display_name,username)
                VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET
                display_name=excluded.display_name,username=excluded.username""",
                (chat.id,actor.id,actor.first_name or "Member",(actor.username or "").lower() or None))
    with conn() as c:
        rows=c.execute("""SELECT user_id,display_name FROM group_members
            WHERE chat_id=? AND user_id<>? ORDER BY display_name""",
            (chat.id,ctx.bot.id)).fetchall()
    members=[]
    for row in rows:
        uid=int(row["user_id"])
        if any(existing[0]==uid for existing in members):
            continue
        # Old cache rows predate leave tracking. Verify current membership before
        # allowing a user into a match; never guess from a stale database row.
        try:
            current=await ctx.bot.get_chat_member(chat.id,uid)
            status=getattr(current,"status",None)
            active=status in ("member","administrator","creator") or (
                status=="restricted" and bool(getattr(current,"is_member",False))
            )
        except BadRequest as exc:
            if "user not found" in str(exc).lower() or "participant_id_invalid" in str(exc).lower():
                try:
                    forget_group_user(chat.id,uid)
                except Exception:
                    log.exception("Could not purge invalid cached couple member user_id=%s",uid)
            else:
                log.warning("Could not verify couple member %s; excluding from this match: %s",uid,exc)
            continue
        except Exception:
            log.exception("Could not verify couple member %s; excluding from this match",uid)
            continue
        if active:
            # Telegram's current member object is authoritative; the cached
            # display_name may be stale after a rename or profile update.
            current_user = getattr(current, "user", None)
            fresh_name = getattr(current_user, "full_name", None) or row["display_name"] or "Member"
            members.append((uid, fresh_name))
        else:
            try:
                forget_group_user(chat.id,uid)
            except Exception:
                log.exception("Could not purge departed couple member user_id=%s",uid)
    if len(members)<2:
        return await msg.reply_text(small_caps_html(
            "💡 <b>NOT ENOUGH MEMBERS YET</b>\nI need at least two members to have chatted in this group after this feature is enabled. Let a few people send messages, then try /couples again."
        ),parse_mode="HTML")
    pair=random.sample(members,2)
    pair_key=tuple(sorted((pair[0][0],pair[1][0])))
    previous=COUPLE_LAST_PAIRS.get(chat.id)
    if len(members)>2 and previous==pair_key:
        import itertools
        alternatives=[p for p in itertools.combinations(members,2) if tuple(sorted((p[0][0],p[1][0])))!=previous]
        if alternatives:
            pair=list(random.choice(alternatives))
    COUPLE_LAST_PAIRS[chat.id]=tuple(sorted((pair[0][0],pair[1][0])))
    percent=random.randint(1,100)
    caption=random.choice(COUPLE_CAPTIONS)
    # Fetch both avatars concurrently; one unavailable/private photo must not
    # block or discard the other member's real profile image.
    photos = await asyncio.gather(*(
        fetch_couple_profile_photo(ctx.bot, uid) for uid, _ in pair
    ))
    try:
        card=build_couple_card(pair[0][1],pair[1][1],photos[0],photos[1],percent,caption)
        output=io.BytesIO()
        card.save(output,format="PNG",optimize=True)
        output.seek(0)
        output.name="sam_couples_match.png"
        compatibility_bar=("▰" * (percent//10))+("▱" * (10-percent//10))
        result_caption=small_caps_html(
            f"💗 <b>COUPLE MATCH</b>\n"
            f"✦ {mention_id(pair[0][0], safe_name(pair[0][1], 'MEMBER 01'))}  ×  {mention_id(pair[1][0], safe_name(pair[1][1], 'MEMBER 02'))} ✦\n"
            f"💞 <b>COMPATIBILITY:</b> {percent}%\n"
            f"{compatibility_bar}\n"
            f"{html.escape(caption)}\n"
        )
        # Send to the chat directly. Reply-to delivery can fail if Telegram no
        # longer exposes the triggering message (for example, after it was deleted).
        await ctx.bot.send_photo(
            chat_id=chat.id,
            photo=output,
            caption=result_caption,
            parse_mode="HTML",
        )
    except Exception:
        log.exception("Could not render couple match card")
        await ctx.bot.send_message(
            chat_id=chat.id,
            text=small_caps_html(
                f"💗 <b>COUPLE MATCH</b>\n{mention_id(pair[0][0], pair[0][1])} × {mention_id(pair[1][0], pair[1][1])}\nCompatibility: <b>{percent}%</b>\n{html.escape(caption)}"
            ),
            parse_mode="HTML",
        )

# The couple card already contains the two selected member mentions in its caption.
# Do not prepend the command invoker (which produced the stray "Aditya" line).
couple._sam_skip_command_mention = True


async def group_tools(update,ctx):
    msg=update.effective_message; chat=update.effective_chat
    cmd=msg.text.split()[0].split("@")[0].lstrip("/").lower() if msg and msg.text else ""
    args=ctx.args or []
    target_user=replied_user(update)
    if target_user and target_user.id == ctx.bot.id:
        target_user=None
    if cmd in {"kick","ban","unban","mute","unmute","warn","warnings","resetwarns","promote","demote"} and not target_user:
        target_user, target_error = await resolve_moderation_target(update,ctx,args)
        if target_error:
            return await msg.reply_text(small_caps_html("⚠️ <b>TARGET NOT FOUND</b>\n"+html.escape(target_error)),parse_mode="HTML")
    reason_line=moderation_reason_line(moderation_reason(update,ctx,cmd))
    if cmd in {"kick","ban","unban","mute","unmute","warn","warnings","resetwarns","promote","demote","pin","unpin","purge","setrules","setwelcome","delsetwelcome","lock","unlock","filters","delfilters","filterlist","addblacklist","removeblock","blocklist","approve","unapprove","setwelcome","delsetwelcome","endgame","save"}:
        if not await group_admin(update,ctx,require_bot_admin=cmd in {"kick","ban","unban","mute","unmute","promote","demote","pin","unpin","purge","approve","unapprove","lock","unlock"}):
            return
    if cmd in {"save","get","notes"}:
        if chat.type not in ("group","supergroup"):
            return await msg.reply_text(small_caps_html("Notes are available in groups only."))
        import json
        try:
            notes_data=json.loads(group_state(chat.id,"notes") or "{}")
            if not isinstance(notes_data,dict):
                notes_data={}
        except (TypeError,ValueError):
            notes_data={}
        if cmd=="save":
            if len(args)<2:
                return await msg.reply_text(small_caps_html("Usage: /save note_name your note text"))
            key=args[0].strip().lower()
            value=" ".join(args[1:]).strip()
            if not key or len(key)>32 or not re.fullmatch(r"[a-z0-9_-]+",key):
                return await msg.reply_text(small_caps_html("Note name: use 1–32 letters, numbers, _ or -."))
            if not value or len(value)>3000:
                return await msg.reply_text(small_caps_html("Note text must be between 1 and 3,000 characters."))
            notes_data[key]=value
            group_state(chat.id,"notes",json.dumps(notes_data,ensure_ascii=False),True)
            return await msg.reply_text(small_caps_html(f"✅ Saved note <code>{html.escape(key)}</code>."),parse_mode="HTML")
        if cmd=="get":
            if not args:
                return await msg.reply_text(small_caps_html("Usage: /get note_name"))
            key=args[0].strip().lower()
            value=notes_data.get(key)
            if value is None:
                return await msg.reply_text(small_caps_html("Note not found. Use /notes to see saved names."))
            return await msg.reply_text(f"📝 <b>{html.escape(key)}</b>\n\n{html.escape(value)}",parse_mode="HTML")
        names=sorted(notes_data)
        listing="\n".join(f"• <code>{html.escape(name)}</code>" for name in names) if names else "No notes saved yet."
        return await msg.reply_text(f"🗂️ <b>GROUP NOTES</b>\n\n{listing}",parse_mode="HTML")
    if cmd in {"ban","mute","unmute","warn","promote","demote"} and not target_user:
        return await msg.reply_text(small_caps_html(
            "⚠️ <b>TARGET REQUIRED</b>\n"
            "Reply to the member, use /command @username, or provide their Telegram user ID. Username lookup works for members Sam has seen in this group."),
            parse_mode="HTML")
    if cmd=="kick":
        # A bare /kick replying to Sam's own message is not a request to kick Sam.
        # Require an explicit target in that case; owner targets still trigger protection.
        replied = replied_user(update)
        if not args and (not replied or replied.id == ctx.bot.id):
            return await msg.reply_text(small_caps_html(
                "⚠️ <b>TARGET REQUIRED</b>\n"
                "Reply to the member's message, or provide their @username / Telegram user ID."),
                parse_mode="HTML")
        # The shared moderation resolver already ran above; reuse its result.
        user_obj = target_user
        if not user_obj:
            return await msg.reply_text(small_caps_html("⚠️ <b>TARGET REQUIRED</b>\nReply to the member or provide a valid Telegram user ID/mention."),parse_mode="HTML")
        if is_protected_moderation_target(user_obj.id,ctx.bot.id):
            return await msg.reply_text(small_caps_html(protected_moderation_reply("kick")))
        if user_obj.id==update.effective_user.id:
            return await msg.reply_text(small_caps_html("⛔ <b>ACTION DENIED</b>\nYou cannot kick yourself."),parse_mode="HTML")
        try:
            member=await ctx.bot.get_chat_member(chat.id,user_obj.id)
            if member.status in ("administrator","creator"):
                return await msg.reply_text(small_caps_html("⛔ <b>ADMIN TARGET</b>\nDemote this member before kicking."),parse_mode="HTML")
            await ctx.bot.ban_chat_member(chat.id,user_obj.id)
            await ctx.bot.unban_chat_member(chat.id,user_obj.id,only_if_banned=True)
            return await msg.reply_text(small_caps_html(
                "✅ <b>USER KICKED</b>\n"
                f"👤 <b>Member:</b> {mention(user_obj)}\n"
                f"🆔 <b>User ID:</b> <code>{user_obj.id}</code>\n"
                f"📍 <b>Group:</b> {html.escape(chat.title or 'this group')}\n"
                f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
                f"{reason_line}"),
                parse_mode="HTML")
        except Exception:
            log.exception("Kick failed in chat %s for user %s",chat.id,user_obj.id)
            return await msg.reply_text(small_caps_html(
                "❌ <b>KICK FAILED</b>\n"
                "Telegram could not complete the request. Verify Sam's administrator status, ban permission, and the target member's status."),
                parse_mode="HTML")
    if cmd=="ban":
        if is_protected_moderation_target(target_user.id,ctx.bot.id):
            return await msg.reply_text(small_caps_html(protected_moderation_reply("ban")))
        await ctx.bot.ban_chat_member(chat.id,target_user.id)
        return await msg.reply_text(small_caps_html(
            "🚫 <b>USER BANNED</b>\n"
            f"👤 <b>Member:</b> {mention(target_user)}\n"
            f"🆔 <b>User ID:</b> <code>{target_user.id}</code>\n"
            f"📍 <b>Group:</b> {html.escape(chat.title or 'Group')}\n"
            f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    if cmd=="unban":
        uid=int(args[0]) if args and args[0].isdigit() else (target_user.id if target_user else None)
        if not uid: return await msg.reply_text(small_caps_html("⚠️ <b>TARGET REQUIRED</b>\nReply to the member, provide a Telegram user ID, or use a known group @username."),parse_mode="HTML")
        if is_protected_moderation_target(uid,ctx.bot.id):
            return await msg.reply_text(small_caps_html(protected_moderation_reply("unban")))
        await ctx.bot.unban_chat_member(chat.id,uid,only_if_banned=True)
        return await msg.reply_text(small_caps_html(
            "✅ <b>USER UNBANNED</b>\n"
            f"🆔 <b>User ID:</b> <code>{uid}</code>\n"
            f"📍 <b>Group:</b> {html.escape(chat.title or 'Group')}\n"
            f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    if cmd in {"mute","unmute"}:
        if is_protected_moderation_target(target_user.id,ctx.bot.id):
            return await msg.reply_text(small_caps_html(protected_moderation_reply(cmd)))
        if cmd=="mute":
            seconds=3600
            if args:
                try: seconds=max(60,min(int(args[0])*60,30*86400))
                except ValueError: pass
            from datetime import timedelta, timezone
            await ctx.bot.restrict_chat_member(chat.id,target_user.id,permissions=__import__("telegram").ChatPermissions(can_send_messages=False),until_date=datetime.now(timezone.utc)+timedelta(seconds=seconds))
            return await msg.reply_text(small_caps_html(
                "🔇 <b>USER MUTED</b>\n"
                f"👤 <b>Member:</b> {mention(target_user)}\n"
                f"⏱️ <b>Duration:</b> {seconds//60} minute(s)\n"
                f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
                f"{reason_line}"),
                parse_mode="HTML")
        from telegram import ChatPermissions
        await ctx.bot.restrict_chat_member(chat.id,target_user.id,permissions=ChatPermissions(can_send_messages=True,can_send_audios=True,can_send_documents=True,can_send_photos=True,can_send_videos=True,can_send_video_notes=True,can_send_voice_notes=True,can_send_polls=True,can_send_other_messages=True,can_add_web_page_previews=True))
        return await msg.reply_text(small_caps_html(
            "🔊 <b>USER UNMUTED</b>\n"
            f"👤 <b>Member:</b> {mention(target_user)}\n"
            f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    if cmd=="warn":
        if is_protected_moderation_target(target_user.id,ctx.bot.id):
            return await msg.reply_text(small_caps_html(protected_moderation_reply("warn")))
        with conn() as c:
            c.execute("INSERT INTO group_warns(chat_id,user_id,warnings) VALUES(?,?,1) ON CONFLICT(chat_id,user_id) DO UPDATE SET warnings=warnings+1",(chat.id,target_user.id))
            n=c.execute("SELECT warnings FROM group_warns WHERE chat_id=? AND user_id=?",(chat.id,target_user.id)).fetchone()["warnings"]
        return await msg.reply_text(small_caps_html(
            "⚠️ <b>WARNING ISSUED</b>\n"
            f"👤 <b>Member:</b> {mention(target_user)}\n"
            f"📊 <b>Total warnings:</b> {n}\n"
            f"🛡️ <b>Issued by:</b> {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    if cmd in {"warnings","resetwarns"}:
        t=target_user
        if not t: return await msg.reply_text(small_caps_html("⚠️ <b>TARGET REQUIRED</b>\nReply to the member's message and run this command again."),parse_mode="HTML")
        with conn() as c:
            if cmd=="resetwarns":
                c.execute("DELETE FROM group_warns WHERE chat_id=? AND user_id=?",(chat.id,t.id))
                return await msg.reply_text(small_caps_html("✅ <b>WARNINGS RESET</b>\nThe member's warning count has been cleared."),parse_mode="HTML")
            r=c.execute("SELECT warnings FROM group_warns WHERE chat_id=? AND user_id=?",(chat.id,t.id)).fetchone()
        return await msg.reply_text(small_caps_html(
            "📋 <b>WARNING SUMMARY</b>\n"
            f"👤 <b>Member:</b> {mention(t)}\n"
            f"📊 <b>Total warnings:</b> {r['warnings'] if r else 0}"),
            parse_mode="HTML")
    if cmd in {"promote","demote"}:
        if cmd=="promote":
            await ctx.bot.promote_chat_member(chat.id,target_user.id,can_manage_chat=True,can_delete_messages=True,can_restrict_members=True,can_invite_users=True,can_pin_messages=True)
        else:
            await ctx.bot.promote_chat_member(chat.id,target_user.id,can_manage_chat=False,can_delete_messages=False,can_restrict_members=False,can_invite_users=False,can_pin_messages=False,can_promote_members=False)
        return await msg.reply_text(small_caps_html(
            ("👑 <b>ADMIN RIGHTS GRANTED</b>" if cmd=="promote" else "🛡️ <b>ADMIN RIGHTS REMOVED</b>")+
            f"\n👤 <b>Member:</b> {mention(target_user)}\n"
            f"🛡️ <b>Action by:</b> {mention(update.effective_user)}"
            f"{reason_line}"),
            parse_mode="HTML")
    if cmd=="pin":
        m=msg.reply_to_message
        if not m: return await msg.reply_text(small_caps_html("⚠️ <b>MESSAGE REQUIRED</b>\nReply to the message you want to pin, then run /pin."),parse_mode="HTML")
        await ctx.bot.pin_chat_message(chat.id,m.message_id); return await msg.reply_text(small_caps_html("📌 <b>MESSAGE PINNED</b>\nThe selected message has been pinned successfully."),parse_mode="HTML")
    if cmd=="unpin":
        m=msg.reply_to_message
        if m: await ctx.bot.unpin_chat_message(chat.id,m.message_id)
        else: await ctx.bot.unpin_all_chat_messages(chat.id)
        return await msg.reply_text(small_caps_html("📌 <b>PIN REMOVED</b>\nThe pinned message has been removed."),parse_mode="HTML")
    if cmd=="purge":
        if not msg.reply_to_message: return await msg.reply_text(small_caps_html("⚠️ <b>MESSAGE RANGE REQUIRED</b>\nReply to the earliest message you want to delete, then run /purge."),parse_mode="HTML")
        start=msg.reply_to_message.message_id; end=msg.message_id
        ids=list(range(start,end+1))[-100:]
        deleted=0
        for mid in ids:
            try:
                await ctx.bot.delete_message(chat.id,mid)
                deleted+=1
            except Exception:
                continue
        await ctx.bot.send_message(chat.id,small_caps_html(f"🧹 <b>PURGE COMPLETED</b>\n{deleted} message(s) were successfully deleted."),parse_mode="HTML",reply_to_message_id=msg.message_id)
        return
    if cmd=="rules":
        rules=group_state(chat.id,"rules")
        return await msg.reply_text(small_caps_html("📜 <b>GROUP RULES</b>\n"+html.escape(rules or "No group rules have been configured yet.")),parse_mode="HTML")
    if cmd=="setrules":
        value=" ".join(args).strip()
        group_state(chat.id,"rules",value,True)
        notice = "The saved rules were removed." if not value else "The new rules have been saved."
        return await msg.reply_text(small_caps_html("✅ <b>GROUP RULES UPDATED</b>\n"+notice),parse_mode="HTML")
    if cmd in {"lock","unlock"}:
        if not args or args[0].lower() != "links":
            return await msg.reply_text(small_caps_html("Usage: /lock links or /unlock links"))
        enabled = cmd == "lock"
        if enabled:
            try:
                bot_member = await ctx.bot.get_chat_member(chat.id, ctx.bot.id)
            except Exception:
                return await msg.reply_text(small_caps_html("Sam's Telegram permissions could not be verified."))
            if not getattr(bot_member, "can_delete_messages", False):
                return await msg.reply_text(small_caps_html("Sam needs the Delete Messages permission before link locking can be enabled."))
        group_state(chat.id,"lock_links","1" if enabled else "0",True)
        return await msg.reply_text(small_caps_html("🔒 Link deletion is now enabled. Admin links are exempt." if enabled else "🔓 Link deletion is now disabled."))
    if cmd=="filters":
        if not args: return await msg.reply_text(small_caps_html("Usage: /filters keyword response text"))
        word=args[0].lower(); val=" ".join(args[1:])
        if not val: return await msg.reply_text(small_caps_html("Please provide the response text for this filter."))
        import json
        data=json.loads(group_state(chat.id,"filters") or "{}"); data[word]=val
        group_state(chat.id,"filters",json.dumps(data,ensure_ascii=False),True)
        return await msg.reply_text(small_caps_html(f"✅ <b>FILTER CREATED</b>\nKeyword: <code>{html.escape(word)}</code>"),parse_mode="HTML")
    if cmd=="delfilters":
        if not args: return await msg.reply_text(small_caps_html("Usage: /delfilters keyword"))
        import json
        data=json.loads(group_state(chat.id,"filters") or "{}"); data.pop(args[0].lower(),None)
        group_state(chat.id,"filters",json.dumps(data,ensure_ascii=False),True); return await msg.reply_text(small_caps_html("✅ <b>FILTER REMOVED</b>\nThe selected keyword filter has been deleted."),parse_mode="HTML")
    if cmd=="filterlist":
        import json
        data=json.loads(group_state(chat.id,"filters") or "{}")
        return await msg.reply_text(small_caps_html("📋 Filters: "+(", ".join(data) if data else "none")))
    if cmd in {"addblacklist","removeblock","blocklist"}:
        import json
        data=json.loads(group_state(chat.id,"blacklist") or "[]")
        if cmd=="addblacklist":
            if not args: return await msg.reply_text(small_caps_html("Usage: /addblacklist word or phrase"))
            word=" ".join(args).lower()
            if word not in data: data.append(word)
        elif cmd=="removeblock":
            if not args: return await msg.reply_text(small_caps_html("Usage: /removeblock word or phrase"))
            word=" ".join(args).lower(); data=[x for x in data if x!=word]
        group_state(chat.id,"blacklist",json.dumps(data,ensure_ascii=False),True)
        return await msg.reply_text(small_caps_html("🚫 <b>GROUP BLACKLIST</b>\n"+html.escape(", ".join(data) if data else "The blacklist is empty.")),parse_mode="HTML")
    if cmd in {"approve","unapprove"}:
        uid=int(args[0]) if args and args[0].isdigit() else (target_user.id if target_user else None)
        if not uid: return await msg.reply_text(small_caps_html("Usage: /approve user_id or /unapprove user_id"))
        if cmd=="approve": await ctx.bot.approve_chat_join_request(chat.id,uid)
        else: await ctx.bot.decline_chat_join_request(chat.id,uid)
        return await msg.reply_text(small_caps_html("✅ <b>JOIN REQUEST PROCESSED</b>\nThe request action was submitted successfully."),parse_mode="HTML")
    if cmd=="setwelcome":
        if not args: return await msg.reply_text(small_caps_html("Usage: /setwelcome Your welcome message"))
        group_state(chat.id,"welcome"," ".join(args),True); return await msg.reply_text(small_caps_html("✅ <b>WELCOME MESSAGE UPDATED</b>\nThe new welcome message is now active."),parse_mode="HTML")
    if cmd=="delsetwelcome":
        group_state(chat.id,"welcome","",True); return await msg.reply_text(small_caps_html("✅ <b>WELCOME MESSAGE REMOVED</b>\nThe custom welcome message has been disabled."),parse_mode="HTML")
    if cmd=="endgame":
        removed=0
        for game_key in list(GAMES):
            if game_key==chat.id or (isinstance(game_key,tuple) and game_key and game_key[0]==chat.id):
                GAMES.pop(game_key,None); removed+=1
        message="🎮 <b>GAME ENDED</b>\nActive in-memory group games were cleared." if removed else "ℹ️ No active in-memory group game was found."
        return await msg.reply_text(small_caps_html(message),parse_mode="HTML")
    if cmd in {"truth","dare"}:
        lang=(args[0].lower() if args else "en")
        truths={"en":["What is one skill you'd like to learn?","What is a small thing that makes your day better?","Which fictional world would you visit?"],
                "hi":["Tum kaunsi skill seekhna chahoge?","Tumhari favourite yaad kaunsi hai?","Kaunsi fictional duniya visit karna chahoge?"]}
        dares={"en":["Describe your day using only three emojis.","Send a kind compliment to someone in this group.","Write a tongue-twister without correcting it."],
               "hi":["Apne din ko sirf 3 emoji mein batao.","Group ke kisi member ki ek achhi baat bolo.","Ek funny tongue-twister likho."]}
        key="hi" if lang in {"hi","hindi"} else "en"
        pool=truths if cmd=="truth" else dares
        return await msg.reply_text(small_caps_html(("🤔 TRUTH: " if cmd=="truth" else "🎯 DARE: ")+random.choice(pool[key])))
    if cmd=="google":
        if not args: return await msg.reply_text(small_caps_html("Usage: /google your question"))
        from urllib.parse import quote_plus
        return await msg.reply_text(small_caps_html("🔎 Search: https://www.google.com/search?q="+quote_plus(" ".join(args))),disable_web_page_preview=True)
    if cmd=="game":
        return await msg.reply_text(small_caps_html("🎮 Quick prompt: use /truth for a conversation question, /dare for a safe prompt, or /puzzle for a puzzle."))
    if cmd=="join":
        return await msg.reply_text(small_caps_html("ℹ️ There is no active joinable game session right now. Try /truth or /puzzle."))
    if cmd=="ping":
        return await msg.reply_text(small_caps_html("🏓 Pong!"))
    if cmd=="developer":
        return await msg.reply_text(small_caps_html(f"👨‍💻 Developer: {OWNER_USERNAME}"))
    if cmd=="info":
        return await msg.reply_text(small_caps_html("✨ Sam AI — group assistant, moderation and fun commands."))
    if cmd == "commands":
        return await msg.reply_text(
            "<b>SAM — AVAILABLE GROUP COMMANDS</b>\n\n"
            "<b>Moderation:</b> /kick · /ban · /unban · /mute · /unmute · /warn · /warnings · /resetwarns · /promote · /demote\n"
            "<b>Message and group tools:</b> /pin · /unpin · /purge · /d · /rules · /setrules · /setwelcome · /delsetwelcome · /lock links · /unlock links · /filters · /delfilters · /filterlist · /addblacklist · /removeblock · /blocklist · /approve · /unapprove · /save · /get · /notes\n"
            "<b>Community:</b> /afk · /back · /groupinfo · /myid\n"
            "<b>Games and fun:</b> /scramble · /guess · /wordchain · /stopgame · /truth · /dare · /game · /join · /endgame · /couples · /g · /puzzle · /tictactoe\n"
            "<b>Translation:</b> Reply to a message with /tr for Hinglish, or add a language such as /tr jp or /tr hindi.\n"
            "<b>Information:</b> /info · /developer · /ping · /admin · /admins · /report\n\n"
            "Some actions require administrator permissions and the bot's required group permissions.",
            parse_mode="HTML")
    return await msg.reply_text(small_caps_html("This command is currently unavailable."))

async def group_text_tools(update,ctx):
    msg=update.effective_message; chat=update.effective_chat; actor=update.effective_user
    if not msg or not msg.text or not chat or chat.type not in ("group","supergroup") or msg.text.startswith("/"): return
    import json
    now=time.time()
    if actor:
        with conn() as c:
            c.execute("DELETE FROM afk_status WHERE chat_id=? AND user_id=?", (chat.id, actor.id))
    target_ids={}
    replied=replied_user(update)
    if replied and replied.id != (actor.id if actor else None):
        target_ids[replied.id]=replied.full_name or replied.first_name or "Member"
    for entity in (msg.entities or []):
        if entity.type == "text_mention" and getattr(entity,"user",None):
            target_ids[entity.user.id]=entity.user.full_name or entity.user.first_name or "Member"
        elif entity.type == "mention":
            username=(msg.parse_entity(entity) or "").lstrip("@").lower()
            if username:
                with conn() as c:
                    row=c.execute("SELECT user_id,display_name FROM group_usernames WHERE chat_id=? AND username=?",(chat.id,username)).fetchone()
                if row:
                    target_ids[row["user_id"]]=row["display_name"] or username
    afk_lines=[]
    for uid, display in list(target_ids.items())[:5]:
        with conn() as c:
            row=c.execute("SELECT reason,last_notice_at FROM afk_status WHERE chat_id=? AND user_id=?",(chat.id,uid)).fetchone()
            if not row or now-(row["last_notice_at"] or 0)<60:
                continue
            c.execute("UPDATE afk_status SET last_notice_at=? WHERE chat_id=? AND user_id=?",(now,chat.id,uid))
        label=f'<a href="tg://user?id={uid}">{html.escape(display)}</a>'
        reason=f" — {html.escape(row['reason'])}" if row["reason"] else ""
        afk_lines.append(f"🌙 {label} is currently AFK{reason}.")
    if afk_lines:
        await msg.reply_text("\n".join(afk_lines),parse_mode=ParseMode.HTML)
    text=msg.text.lower()
    has_link = bool(re.search(r"(https?://|www\.|t\.me/|telegram\.me/)", text, re.I)) or any(getattr(entity, "type", "") in {"url", "text_link"} for entity in (msg.entities or []))
    if group_state(chat.id,"lock_links") == "1" and has_link:
        try:
            member = await ctx.bot.get_chat_member(chat.id, actor.id)
            if not is_admin_status(member.status):
                await msg.delete()
                return
        except Exception:
            log.warning("Could not verify sender admin status for link lock in chat %s", chat.id, exc_info=True)
    blocked=json.loads(group_state(chat.id,"blacklist") or "[]")
    if any(w and w in text for w in blocked):
        try: await msg.delete()
        except Exception: pass
        return
    filters_data=json.loads(group_state(chat.id,"filters") or "{}")
    for word,reply in filters_data.items():
        if word in text:
            await msg.reply_text(reply,parse_mode=None); break

async def translate_command(update, ctx):
    """Translate a replied-to message; default output is natural Roman Hinglish."""
    msg = update.effective_message
    if not msg:
        return
    target = msg.reply_to_message
    log.info(
        "SAM command received name=tr update_id=%s chat_id=%s message_id=%s reply_to=%s user_id=%s",
        getattr(update, "update_id", None), getattr(getattr(msg, "chat", None), "id", None),
        getattr(msg, "message_id", None), getattr(target, "message_id", None),
        getattr(getattr(update, "effective_user", None), "id", None),
    )
    source = (target.text or target.caption or "").strip() if target else ""
    if not source:
        return await msg.reply_text(
            "Reply to any text message with /tr to translate it into Hinglish.\n"
            "Examples: /tr jp · /tr japanese · /tr hindi · /tr french"
        )
    if len(source) > 6000:
        return await msg.reply_text("That message is too long to translate. Please use a message under 6,000 characters.")

    requested = " ".join(ctx.args or []).strip()
    aliases = {
        "jp": "Japanese", "ja": "Japanese", "jpn": "Japanese",
        "hi": "Hindi", "hin": "Hindi", "en": "English", "eng": "English",
        "bn": "Bengali", "bangla": "Bengali", "ur": "Urdu", "ar": "Arabic",
        "ko": "Korean", "kr": "Korean", "zh": "Chinese", "cn": "Chinese",
        "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
        "pt": "Portuguese", "ru": "Russian", "tr": "Turkish",
    }
    if not requested or requested.lower() in {"hinglish", "hng", "roman hindi"}:
        language = "natural Roman Hinglish (Hindi written in Latin letters, mixed naturally with common English)"
        heading = "HINGLISH"
    else:
        language = aliases.get(requested.lower(), requested)
        heading = language.upper()

    if not KEY:
        return await msg.reply_text("Translation is temporarily unavailable because the translation service is not configured.")

    prompt = (
        "Translate the source message faithfully into " + language + ". "
        "Preserve meaning, tone, emojis, names, usernames, URLs, and line breaks. "
        "Do not answer, explain, summarize, or add commentary. Return only the translated text. "
        "Keep names and links unchanged.\n\nSOURCE MESSAGE:\n" + source
    )
    try:
        timeout = httpx.Timeout(30.0, connect=6.0)
        client = await get_groq_http_client()
        response = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {KEY}"},
            json={"model": MODEL, "temperature": 0.1, "max_tokens": 1800,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=timeout,
        )
        response.raise_for_status()
        translated = (response.json().get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
        if not translated:
            raise ValueError("Empty translation response")
        return await safe_reply_text(
            msg, "🌐 <b>" + html.escape(heading) + " TRANSLATION</b>\n\n" + html.escape(translated),
            parse_mode="HTML", disable_web_page_preview=True,
            reply_to_message_id=target.message_id,
        )
    except Exception:
        log.exception("Translation command failed")
        return await safe_reply_text(msg,"Translation failed right now. Please try again in a moment.")


async def safe_group_tools(update, ctx):
    try:
        await group_tools(update, ctx)
    except Exception as exc:
        msg = update.effective_message
        command = (msg.text.split()[0] if msg and msg.text else "unknown")
        log.exception("Group command failed command=%s update_id=%s", command, getattr(update, "update_id", None))
        # A timeout/network error has an ambiguous delivery outcome: Telegram may
        # already have accepted the command response. Do not send a second message.
        if isinstance(exc, (NetworkError, TimedOut, RetryAfter)):
            return
        if msg:
            try:
                await safe_reply_text(
                    msg,
                    small_caps_html("❌ <b>COMMAND FAILED</b>\\nTelegram could not complete this action. Check the command format and Sam's administrator permissions, then try again."),
                    parse_mode="HTML",
                )
            except Exception:
                log.exception("Could not send group command failure notice")

async def sam_error_handler(update, ctx):
    error = ctx.error
    msg = getattr(update, "effective_message", None)
    command = (msg.text.split()[0] if msg and msg.text else "unknown")
    log.error(
        "Unhandled Telegram update error command=%s update_id=%s",
        command, getattr(update, "update_id", None),
        exc_info=(type(error), error, error.__traceback__) if error else None,
    )
    # Never retry a user-visible send after a timeout: the original response may
    # have reached Telegram even when the HTTP acknowledgement was lost.
    if isinstance(error, (NetworkError, TimedOut, RetryAfter)):
        return
    if msg and msg.text and msg.text.startswith("/"):
        try:
            await safe_reply_text(
                msg,
                small_caps_html("❌ <b>COMMAND ERROR</b>\nAn unexpected error occurred while processing this command. Please try again later."),
                parse_mode="HTML",
            )
        except Exception:
            log.exception("Could not send command error notice")


async def set_sam_commands(application):
    # Resolve the real Telegram handle at startup; it is separate from the display name.
    global BOT_USERNAME
    try:
        bot_profile = await application.bot.get_me()
        BOT_USERNAME = (bot_profile.username or "").lstrip("@")
    except Exception:
        log.debug("Could not resolve the Telegram bot username during startup", exc_info=True)
    # Retain curated descriptions and include every registered command where possible.
    commands = [
        ("start", "sᴛᴀʀᴛ sᴀᴍ ᴀɴᴅ ᴏᴘᴇɴ ᴛʜᴇ ᴍᴀɪɴ ᴍᴇɴᴜ"),
        ("menu", "ᴏᴘᴇɴ sᴀᴍ ғᴇᴀᴛᴜʀᴇ ᴍᴇɴᴜ"),
        ("myid", "sʜᴏᴡ ʏᴏᴜʀ ᴛᴇʟᴇɢʀᴀᴍ ɪᴅ"),
        ("groupinfo", "sʜᴏᴡ ɢʀᴏᴜᴘ ᴅᴇᴛᴀɪʟs"),
        ("afk", "mᴀʀᴋ ʏᴏᴜʀsᴇʟғ ᴀᴡᴀʏ"),
        ("back", "ᴄʟᴇᴀʀ ʏᴏᴜʀ ᴀғᴋ sᴛᴀᴛᴜs"),
        ("save", "sᴀᴠᴇ ᴀ ɢʀᴏᴜᴘ ɴᴏᴛᴇ"),
        ("get", "ʀᴇᴀᴅ ᴀ sᴀᴠᴇᴅ ɴᴏᴛᴇ"),
        ("notes", "ʟɪsᴛ ɢʀᴏᴜᴘ ɴᴏᴛᴇs"),
        ("g", "ɢᴜᴇss ᴛʜᴇ ᴀᴜᴛᴏ ᴇᴠᴇɴᴛ ɴᴜᴍʙᴇʀ 100–999"),
        ("scramble", "ᴜɴsᴄʀᴀᴍʙʟᴇ ᴀ ᴡᴏʀᴅ"), ("guess", "ɢᴜᴇss ᴀ ɴᴜᴍʙᴇʀ ғʀᴏᴍ 1 ᴛᴏ 100"),
        ("wordchain", "ᴘʟᴀʏ ᴛʜᴇ ᴡᴏʀᴅ ᴄʜᴀɪɴ"), ("stopgame", "sᴛᴏᴘ ᴛʜᴇ ᴀᴄᴛɪᴠᴇ ᴄʜᴀᴛ ɢᴀᴍᴇ"),
        ("couples", "ɢᴇɴᴇʀᴀᴛᴇ ᴀ ᴘʀᴇᴍɪᴜᴍ ᴍᴀᴛᴄʜ ᴄᴀʀᴅ ғᴏʀ ᴛᴡᴏ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀs"),
        ("help", "ʜᴇʟᴘ ᴀɴᴅ ᴛɪᴘs ғᴏʀ ᴜsɪɴɢ sᴀᴍ"),
        ("about", "ᴀʙᴏᴜᴛ sᴀᴍ"),
        ("profile", "ᴠɪᴇᴡ ʏᴏᴜʀ ᴘʀᴏғɪʟᴇ ᴀɴᴅ sᴛᴀᴛs"),
        ("bal", "ᴄʜᴇᴄᴋ ʏᴏᴜʀ ᴄᴏɪɴ ʙᴀʟᴀɴᴄᴇ"),
        ("level", "ᴠɪᴇᴡ ʏᴏᴜʀ ʟᴇᴠᴇʟ ᴀɴᴅ ᴇxᴘᴇʀɪᴇɴᴄᴇ"),
        ("xp", "ᴄʜᴇᴄᴋ ʏᴏᴜʀ xᴘ ᴘʀᴏɢʀᴇss"),
        ("rank", "ᴠɪᴇᴡ ʏᴏᴜʀ ʀᴀɴᴋ"),
        ("streak", "ᴄʜᴇᴄᴋ ʏᴏᴜʀ ᴅᴀɪʟʏ sᴛʀᴇᴀᴋ"),
        ("leaderboard", "sᴇᴇ ᴛʜᴇ ᴛᴏᴘ ɢʀᴏᴜᴘ ᴍᴇᴍʙᴇʀs"),
        ("daily", "ᴄʟᴀɪᴍ ʏᴏᴜʀ ᴅᴀɪʟʏ ʀᴇᴡᴀʀᴅ"),
        ("work", "ᴇᴀʀɴ ᴄᴏɪɴs ᴡɪᴛʜ ᴡᴏʀᴋ"),
        ("give", "ɢɪᴠᴇ ᴄᴏɪɴs ᴛᴏ ᴀ ғʀɪᴇɴᴅ"),
        ("rob", "ᴛʀʏ ᴛʜᴇ ɢʀᴏᴜᴘ ᴄᴏɪɴ ɢᴀᴍᴇ"),
        ("kill", "sᴛᴀʀᴛ ᴀ ᴘʟᴀʏғᴜʟ ɢʀᴏᴜᴘ ɢᴀᴍᴇ"),
        ("revive", "ʀᴇᴠɪᴠᴇ ᴀ ᴘʟᴀʏᴇʀ ɪɴ ᴛʜᴇ ɢᴀᴍᴇ"),
        ("protect", "ᴜsᴇ ᴘʀᴏᴛᴇᴄᴛɪᴏɴ ɪɴ ᴛʜᴇ ɢᴀᴍᴇ"),
        ("top", "sᴇᴇ ᴛᴏᴘ ᴘʟᴀʏᴇʀs"),
        ("puzzle", "ᴘʟᴀʏ ᴀ ᴘᴜᴢᴢʟᴇ"),
        ("tictactoe", "ᴘʟᴀʏ ᴛɪᴄ-ᴛᴀᴄ-ᴛᴏᴇ"),
        ("waifu", "ɪᴅᴇɴᴛɪғʏ ᴀ ғɪᴄᴛɪᴏɴᴀʟ ᴄʜᴀʀᴀᴄᴛᴇʀ ғʀᴏᴍ ᴀɴ ɪᴍᴀɢᴇ"),
        ("url", "ᴜᴘʟᴏᴀᴅ ᴀ ʀᴇᴘʟɪᴇᴅ ɪᴍᴀɢᴇ ᴀɴᴅ ɢᴇᴛ ɪᴛs ᴅɪʀᴇᴄᴛ ᴜʀʟ"),
        ("addf", "ᴀᴅᴅ ᴀ ғʀɪᴇɴᴅ ᴡɪᴛʜ ᴀ ᴛᴀɢ"),
        ("tag", "ᴛᴀɢ ʏᴏᴜʀ sᴀᴠᴇᴅ ғʀɪᴇɴᴅs"),
        ("t", "sʜᴏʀᴛᴄᴜᴛ ᴛᴏ ᴛᴀɢ sᴀᴠᴇᴅ ғʀɪᴇɴᴅs"),
        ("ctag", "ᴄʜᴀɴɢᴇ ᴀ ғʀɪᴇɴᴅ's ᴛᴀɢ"),
        ("delf", "ᴅᴇʟᴇᴛᴇ ᴀ sᴀᴠᴇᴅ ғʀɪᴇɴᴅ"),
        ("allf", "ʟɪsᴛ ʏᴏᴜʀ sᴀᴠᴇᴅ ғʀɪᴇɴᴅs"),
        ("friend", "ᴄᴏᴜɴᴛ ʏᴏᴜʀ sᴀᴠᴇᴅ ғʀɪᴇɴᴅs"),
        ("friends", "ғʀɪᴇɴᴅ sʏsᴛᴇᴍ ʜᴇʟᴘ"),
        ("setemoji", "sᴇᴛ ʏᴏᴜʀ ғʀɪᴇɴᴅ ᴛᴀɢ ᴇᴍᴏᴊɪ"),
        ("report", "ᴄᴏɴᴛᴀᴄᴛ ɢʀᴏᴜᴘ ᴀᴅᴍɪɴs"),
        ("commands", "ᴠɪᴇᴡ ᴀʟʟ ɢʀᴏᴜᴘ ᴄᴏᴍᴍᴀɴᴅs"),
        ("kick", "ʀᴇᴍᴏᴠᴇ ᴀ ᴍᴇᴍʙᴇʀ"), ("mute", "ᴍᴜᴛᴇ ᴀ ᴍᴇᴍʙᴇʀ"),
        ("unmute", "ᴜɴᴍᴜᴛᴇ ᴀ ᴍᴇᴍʙᴇʀ"), ("unban", "ᴜɴʙᴀɴ ᴀ ᴍᴇᴍʙᴇʀ"), ("warn", "ᴡᴀʀɴ ᴀ ᴍᴇᴍʙᴇʀ"),
        ("warnings", "ᴄʜᴇᴄᴋ ᴡᴀʀɴɪɴɢs"), ("resetwarns", "ʀᴇsᴇᴛ ᴡᴀʀɴɪɴɢs"),
        ("promote", "ᴘʀᴏᴍᴏᴛᴇ ᴀ ᴍᴇᴍʙᴇʀ"), ("demote", "ᴅᴇᴍᴏᴛᴇ ᴀɴ ᴀᴅᴍɪɴ"),
        ("pin", "ᴘɪɴ ᴀ ᴍᴇssᴀɢᴇ"), ("unpin", "ᴜɴᴘɪɴ ᴀ ᴍᴇssᴀɢᴇ"),
        ("purge", "ᴅᴇʟᴇᴛᴇ ʀᴇᴄᴇɴᴛ ᴍᴇssᴀɢᴇs"), ("rules", "sʜᴏᴡ ɢʀᴏᴜᴘ ʀᴜʟᴇs"),
        ("setrules", "sᴇᴛ ɢʀᴏᴜᴘ ʀᴜʟᴇs"), ("lock", "ʟᴏᴄᴋ ɢʀᴏᴜᴘ ʟɪɴᴋs"), ("unlock", "ᴜɴʟᴏᴄᴋ ɢʀᴏᴜᴘ ʟɪɴᴋs"), ("filters", "ᴀᴅᴅ ᴀ ᴄʜᴀᴛ ғɪʟᴛᴇʀ"),
        ("delfilters", "ʀᴇᴍᴏᴠᴇ ᴀ ғɪʟᴛᴇʀ"), ("filterlist", "ʟɪsᴛ ғɪʟᴛᴇʀs"),
        ("addblacklist", "ᴀᴅᴅ ᴀ ʙʟᴀᴄᴋʟɪsᴛ ᴡᴏʀᴅ"), ("removeblock", "ʀᴇᴍᴏᴠᴇ ʙʟᴀᴄᴋʟɪsᴛ ᴡᴏʀᴅ"),
        ("blocklist", "sʜᴏᴡ ʙʟᴀᴄᴋʟɪsᴛ"), ("approve", "ᴀᴘᴘʀᴏᴠᴇ ᴀ ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ"),
        ("unapprove", "ᴅᴇᴄʟɪɴᴇ ᴀ ᴊᴏɪɴ ʀᴇǫᴜᴇsᴛ"), ("setwelcome", "sᴇᴛ ᴡᴇʟᴄᴏᴍᴇ ᴛᴇxᴛ"),
        ("delsetwelcome", "ʀᴇᴍᴏᴠᴇ ᴡᴇʟᴄᴏᴍᴇ ᴛᴇxᴛ"), ("endgame", "ᴇɴᴅ ᴛʜᴇ ɢʀᴏᴜᴘ ɢᴀᴍᴇ"),
        ("truth", "ᴛʀᴜᴛʜ ǫᴜᴇsᴛɪᴏɴ"), ("dare", "sᴀғᴇ ғᴜɴ ᴅᴀʀᴇ"),
        ("tr", "ᴛʀᴀɴsʟᴀᴛᴇ ᴀ ʀᴇᴘʟɪᴇᴅ ᴍᴇssᴀɢᴇ"), ("google", "sᴇᴀʀᴄʜ ᴛʜᴇ ᴡᴇʙ"),
        ("game", "ɢᴇᴛ ᴀ ǫᴜɪᴄᴋ ɢᴀᴍᴇ ᴘʀᴏᴍᴘᴛ"), ("join", "ᴄʜᴇᴄᴋ ғᴏʀ ᴀᴄᴛɪᴠᴇ ɢᴀᴍᴇs"),
        ("info", "ᴀʙᴏᴜᴛ sᴀᴍ"), ("developer", "sᴀᴍ ᴅᴇᴠᴇʟᴏᴘᴇʀ"), ("ping", "ᴄʜᴇᴄᴋ ʙᴏᴛ ʀᴇsᴘᴏɴsᴇ"), ("d", "ᴅᴇʟᴇᴛᴇ ᴛʜᴇ ʀᴇᴘʟɪᴇᴅ ᴍᴇssᴀɢᴇ"),
        ("q", "ᴄʀᴇᴀᴛᴇ ᴀ ǫᴜᴏᴛᴇ ᴏʀ ᴛᴇxᴛ sᴛɪᴄᴋᴇʀ"),
        ("qr", "ǫᴜᴏᴛᴇ ᴀ ʀᴇᴘʟɪᴇᴅ ᴍᴇssᴀɢᴇ ᴀs ᴀ sᴛɪᴄᴋᴇʀ"),
        ("sticker", "ᴄᴏɴᴠᴇʀᴛ ᴀ ʀᴇᴘʟɪᴇᴅ ᴘʜᴏᴛᴏ ᴛᴏ ᴀ sᴛɪᴄᴋᴇʀ"),
        ("own", "sᴀᴠᴇ ᴀ ʀᴇᴘʟɪᴇᴅ sᴛɪᴄᴋᴇʀ ᴛᴏ ʏᴏᴜʀ ᴘᴀᴄᴋ"),
        ("pack", "ᴏᴘᴇɴ ʏᴏᴜʀ ᴘᴇʀsᴏɴᴀʟ sᴛɪᴄᴋᴇʀ ᴘᴀᴄᴋ"),
        ("stickerhelp", "ᴏᴘᴇɴ ᴛʜᴇ sᴛɪᴄᴋᴇʀ sᴛᴜᴅɪᴏ ɢᴜɪᴅᴇ"),
        ("love", "sᴇɴᴅ ᴀ ғʀɪᴇɴᴅʟʏ ʟᴏᴠᴇ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("hug", "sᴇɴᴅ ᴀ ғʀɪᴇɴᴅʟʏ ʜᴜɢ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("miss", "sᴇɴᴅ ᴀ ᴍɪss-ʏᴏᴜ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("care", "sᴇɴᴅ ᴀ ᴄᴀʀɪɴɢ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("blush", "sᴇɴᴅ ᴀ ʙʟᴜsʜ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("shy", "sᴇɴᴅ ᴀ sʜʏ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("laugh", "sᴇɴᴅ ᴀ ʟᴀᴜɢʜ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("funny", "sᴇɴᴅ ᴀ ғᴜɴɴʏ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("wtf", "ʀᴇᴀᴄᴛ ᴡɪᴛʜ ᴡʜᴀᴛ-ᴛʜᴇ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("wow", "sᴇɴᴅ ᴀ ᴡᴏᴡ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("bruh", "sᴇɴᴅ ᴀ ʙʀᴜʜ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("troll", "sᴇɴᴅ ᴀ ᴘʟᴀʏғᴜʟ ᴛʀᴏʟʟ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("aura", "sʜᴏᴡ ʏᴏᴜʀ ᴀᴜʀᴀ"),
        ("swag", "sʜᴏᴡ ʏᴏᴜʀ sᴡᴀɢ"),
        ("dance", "ᴅᴀɴᴄᴇ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("happy", "ʜᴀᴘᴘʏ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("sad", "sᴀᴅ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("cry", "ᴄʀʏɪɴɢ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("mad", "ᴀɴɢʀʏ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("scared", "sᴄᴀʀᴇᴅ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("excited", "ᴇxᴄɪᴛᴇᴅ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("welcome", "ᴡᴇʟᴄᴏᴍᴇ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("bye", "sᴀʏ ɢᴏᴏᴅʙʏᴇ"),
        ("sorry", "sᴇɴᴅ ᴀɴ ᴀᴘᴏʟᴏɢʏ ʀᴇᴀᴄᴛɪᴏɴ"),
        ("slap", "ᴘʟᴀʏғᴜʟ ɢᴀᴍᴇ ʀᴇᴀᴄᴛɪᴏɴ"),
    ]
    small_caps = str.maketrans(
        "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀᴛᴜᴠᴡʏᴢ",
        "abcdefghijklmnopqrtuvwyz",
    )
    descriptions = {
        name: description.translate(small_caps).capitalize()
        for name, description in commands
    }
    registered = set()
    for handlers in application.handlers.values():
        for handler in handlers:
            for name in getattr(handler, "commands", ()):
                registered.add(str(name).lower())

    # Telegram permits at most 100 commands per scope. Keep all core, admin,
    # and Sticker Studio entries visible; secondary aliases/reactions stay in /help.
    menu_hidden = {"commands", "slap", "sad", "cry", "mad", "scared", "excited"}
    ordered_names = list(dict.fromkeys(name for name, _ in commands if name not in menu_hidden))
    for name in sorted(registered):
        if name not in descriptions:
            descriptions[name] = "Use /help for command instructions."
            ordered_names.append(name)

    # Telegram enforces a 100-command limit for each scope.
    telegram_commands = [
        BotCommand(name, descriptions[name][:256])
        for name in ordered_names[:100]
    ]
    for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats(), BotCommandScopeAllGroupChats()):
        try:
            await application.bot.set_my_commands(telegram_commands, scope=scope)
        except Exception:
            log.exception("Could not synchronize the Telegram command menu for %s", type(scope).__name__)


def build_application():
    if not TOKEN: raise RuntimeError("BOT_TOKEN missing. Set it in Vercel environment variables.")
    init(); app=Application.builder().token(TOKEN).defaults(Defaults(parse_mode=ParseMode.HTML)).post_init(post_init).build()
    commands={
        "start":start,"menu":start,"g":number_guess,"help":help_cmd,"about":about,"profile":profile,"bal":bal,"couples":couple,"couple":couple,"myid":myid,"groupinfo":groupinfo,"afk":afk,"back":back,
        "level":level_cmd,"xp":level_cmd,"rank":rank_cmd,"streak":streak_cmd,
        "leaderboard":leaderboard,"daily":daily,"work":work,"give":give,"rob":rob,
        "kill":kill,"revive":revive,"protect":protect,"top":top,"puzzle":puzzle,
        "tictactoe":tictactoe,"scramble":chat_game_command,"guess":chat_game_command,"wordchain":chat_game_command,"stopgame":chat_game_command,"waifu":waifu,"url":url_command,"broadcast":broadcast,"ban":ban_one,"d":delete_replied_message,
        "unban":unban_one,"banall":banall,"say":say,
        "addf":add_friend,"tag":tag_friends,"t":tag_friends,"ctag":change_friend_tag,
        "delf":delete_friend,"allf":all_friends,"friend":friend_count,"friends":friends_help,
        "setemoji":set_friend_emoji,"admin":admin_list,"admins":admin_list,"report":report_admins}
    for name,fn in commands.items(): app.add_handler(CommandHandler(name,fn))
    app.add_handler(CommandHandler("tr", translate_command))
    group_names=("kick","mute","unmute","warn","warnings","resetwarns","promote","demote","pin","unpin","purge","rules","filterlist","setrules","filters","delfilters","addblacklist","removeblock","blocklist","approve","unapprove","setwelcome","delsetwelcome","lock","unlock","endgame","truth","dare","google","game","join","info","developer","ping","commands","save","get","notes")
    # Keep Telegram command registration deterministic and avoid duplicate handlers.
    for name in unique_command_names(group_names):
        app.add_handler(CommandHandler(name, safe_group_tools))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.TEXT & filters.Regex(re.compile(r"^\.d(?:@\w+)?$",re.I)),safe_delete_shortcut),group=-1)
    app.add_handler(MessageHandler(filters.ChatType.GROUPS,remember_group_message),group=-2)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,chat_game_text),group=2)
    # Member username caching is folded into remember_group_message's transaction.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,group_text_tools),group=1)
    for name in ACTIONS:
        app.add_handler(CommandHandler(name,action))
        app.add_handler(CommandHandler("add"+name,add_sticker))
        app.add_handler(CommandHandler("remove"+name,remove_sticker))
    app.add_handler(ChatMemberHandler(bot_membership_changed, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(member_left, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(banall_confirm,pattern=r"^banall:(yes|no)$"))
    app.add_handler(CallbackQueryHandler(ttt_move,pattern=r"^ttt:"))
    app.add_handler(CallbackQueryHandler(buttons,pattern=r"^(menu_ai|menu_social|menu_stickers|menu_friends|menu_profile|menu_economy|menu_games|menu_admin|menu_all|menu_how|back)$"))
    app.add_handler(MessageHandler(filters.PHOTO & filters.CaptionRegex(r"^/waifu"),waifu))
    app.add_handler(MessageHandler(filters.Sticker.ALL,sticker_reply))
    app.add_handler(MessageHandler(filters.VOICE,voice_chat_reply))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,chat_reply),group=3)
    app.add_error_handler(sam_error_handler)
    return app

async def post_init(application):
    """Install every feature handler after Telegram initialization for polling mode."""
    from sticker_studio import install_sticker_studio

    await install_sticker_studio(application)
    install_command_mention_middleware(application)
    await set_sam_commands(application)


def main():
    build_application().run_polling()

if __name__=="__main__":
    main()
