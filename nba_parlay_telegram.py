import html
import os
import time
from datetime import datetime, timezone
import requests
import pandas as pd
from nba_api.stats.static import players
from nba_api.stats.endpoints import playergamelog

# ================= CONFIGURATION =================
ODDS_API_KEY = os.environ.get("ODDS_API_KEY")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

REGIONS = "us"
SEASON = "2026-27"
TARGET_WIN_CHANCE = 60.0   # 60%+ = BET Verdict
MAX_LEGS = 4               # Top 4 mixed-sport picks sa parlay

# NBA Player Props Settings (6 credits/day para sa 2 games)
NBA_MAX_GAMES = 2
MIN_NBA_ODDS = 1.25
MIN_AVG_MINUTES = 22.0
MIN_SAMPLE_GAMES = 7
MAX_NBA_ERRORS = 3         # Kung 3x mag-timeout ang NBA.com, skip na sa props para mabilis

# Ibang Sports sa BC.Game (1 credit lang bawat sport para sa lahat ng laro)
OTHER_SPORTS = [
    ("basketball_nba", "NBA (Moneyline)"),
    ("icehockey_nhl", "NHL"),
    ("soccer_epl", "EPL Soccer"),
    ("mma_mixed_martial_arts", "UFC / MMA"),
    ("americanfootball_nfl", "NFL"),
]
# Odds range para sa 60%–83% implied win chance (safe favorites)
MIN_FAV_ODDS = 1.20
MAX_FAV_ODDS = 1.67
# =================================================

def send_telegram_message(text, is_html=True):
    """Safe Telegram sender na may fallback sa plain text kung magka-error ang formatting."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Missing Telegram credentials.")
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
    }
    if is_html:
        payload["parse_mode"] = "HTML"

    try:
        res = requests.post(url, json=payload, timeout=10)
        if res.status_code != 200 and is_html:
            requests.post(url, json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": text.replace("<b>", "").replace("</b>", "")
                            .replace("<i>", "").replace("</i>", "")
                            .replace("<code>", "").replace("</code>", "")
            }, timeout=10)
    except Exception as e:
        print(f"Telegram Error: {e}")

def esc(val):
    """Escapes special characters para hindi mag-crash ang Telegram HTML parser."""
    return html.escape(str(val))

def parse_minutes(min_val):
    if pd.isna(min_val):
        return 0.0
    if isinstance(min_val, (int, float)):
        return float(min_val)
    if ":" in str(min_val):
        mins, secs = str(min_val).split(":")
        return float(mins) + (float(secs) / 60.0)
    try:
        return float(min_val)
    except Exception:
        return 0.0

def get_nba_player_score(player_name, stat_col, line, last_n=10):
    matched = players.find_players_by_full_name(player_name)
    if not matched:
        return None
    player_id = matched[0]["id"]

    time.sleep(0.5)
    log = playergamelog.PlayerGameLog(
        player_id=player_id,
        season=SEASON,
        season_type_all_star="Regular Season",
        timeout=15  # Pinipigilan ang pag-hang nang 20+ minutes
    )
    frames = log.get_data_frames()
    if not frames or frames[0].empty:
        return None

    df = frames[0].head(last_n).copy()
    if len(df) < MIN_SAMPLE_GAMES:
        return None

    df["MIN_FLOAT"] = df["MIN"].apply(parse_minutes)
    avg_min_10 = df["MIN_FLOAT"].mean()
    avg_min_3 = df["MIN_FLOAT"].head(3).mean()

    if avg_min_10 < MIN_AVG_MINUTES:
        return None

    last_game_dt = pd.to_datetime(str(df.iloc[0]["GAME_DATE"]))
    days_rest = max(0, (datetime.now() - last_game_dt).days)

    avg_l10 = df[stat_col].mean()
    hits_l10 = len(df[df[stat_col] > line])
    hit_rate_l10 = hits_l10 / len(df)

    df_l5 = df.head(5)
    hits_l5 = len(df_l5[df_l5[stat_col] > line])
    hit_rate_l5 = hits
    
