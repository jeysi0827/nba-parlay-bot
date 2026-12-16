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

SPORT = "basketball_nba"
REGIONS = "us"
PROP_MARKETS = "player_points,player_rebounds,player_assists"
SEASON = "2026-27"

LAST_N_GAMES = 10
MAX_GAMES_TO_SCAN = 3     # 3 games/day = 9 credits/day (~270/month)
MIN_HIT_RATE = 0.70       # 70% pataas na winning chance (7/10 o mas mataas)
MIN_ODDS = 1.25           # Iwasan ang sobrang babang odds
MAX_LEGS = 3              # 2 to 3 legs parlay
MIN_AVG_MINUTES = 24.0    # Minimum avg minutes sa last 10 games
MIN_LAST3_MINUTES = 22.0  # Minimum avg minutes sa last 3 games
# =================================================

def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown"
    }
    requests.post(url, json=payload, timeout=10)

def parse_minutes(min_val):
    if pd.isna(min_val):
        return 0.0
    if isinstance(min_val, (int, float)):
        return float(min_val)
    if ":" in str(min_val):
        mins, secs = str(min_val).split(":")
        return float(mins) + (float(secs) / 60.0)
    return float(min_val)

def get_player_prop_hit_rate(player_name, stat_col, line, last_n=10):
    matched = players.find_players_by_full_name(player_name)
    if not matched:
        return None
    player_id = matched[0]["id"]

    try:
        time.sleep(0.6)
        log = playergamelog.PlayerGameLog(
            player_id=player_id,
            season=SEASON,
            season_type_all_star="Regular Season"
        )
        df = log.get_data_frames()[0].head(last_n).copy()
        if df.empty or len(df) < 5:
            return None

        df["MIN_FLOAT"] = df["MIN"].apply(parse_minutes)
        avg_min_10 = df["MIN_FLOAT"].mean()
        avg_min_3 = df["MIN_FLOAT"].head(3).mean()

        if avg_min_10 < MIN_AVG_MINUTES or avg_min_3 < MIN_LAST3_MINUTES:
            return None
        if avg_min_3 < (avg_min_10 * 0.75):
            return None

        hits = len(df[df[stat_col] > line])
        return {
            "hit_rate": hits / len(df),
            "record": f"{hits}/{len(df)}",
            "avg": round(df[stat_col].mean(), 1),
            "min_avg": round(avg_min_10, 1),
            "min_last3": round(avg_min_3, 1)
        }
    except Exception:
        return None

def run_nba_parlay_bot():
    events_url = f"https://api.the-odds-api.com/v4/sports/{SPORT}/events"
    events_res = requests.get(events_url, params={"apiKey": ODDS_API_KEY})
    if events_res.status_code != 200:
        send_telegram_message(f"⚠️ *API Error:* {events_res.text}")
        return

    all_events = events_res.json()
    now_utc = datetime.now(timezone.utc)
    todays_events = []
    for ev in all_events:
        commence = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
        hours_until_game = (commence - now_utc).total_seconds() / 3600
        if 0 <= hours_until_game <= 24:
            todays_events.append(ev)

    if not todays_events:
        send_telegram_message("🏀 *NBA Parlay Bot:* Walang naka-schedule na NBA games sa susunod na 24 oras.")
        return

    games_to_process = todays_events[:MAX_GAMES_TO_SCAN]
    market_to_stat = {
        "player_points": "PTS",
        "player_rebounds": "REB",
        "player_assists": "AST"
    }

    all_picks = []
    stats_cache = {}
    remaining_quota = "N/A"

    for game in games_to_process:
        event_id = game["id"]
        matchup = f"{game['away_team']} @ {game['home_team']}"

        props_url = f"https://api.the-odds-api.com/v4/sports/{SPORT}/events/{event_id}/odds"
        params = {
            "apiKey": ODDS_API_KEY,
            "regions": REGIONS,
            "markets": PROP_MARKETS,
            "oddsFormat": "decimal"
        }
        res = requests.get(props_url, params=params)
        remaining_quota = res.headers.get("x-requests-remaining", "N/A")
        data = res.json()

        bookmakers = data.get("bookmakers", [])
        if not bookmakers:
            continue

        for market in bookmakers[0].get("markets", []):
            stat_col = market_to_stat.get(market["key"])
            if not stat_col:
                continue

            for outcome in market.get("outcomes", []):
                if outcome["name"] != "Over":
                    continue

                player_name = outcome["description"]
                line = outcome["point"]
                decimal_odds = outcome["price"]

                # Iwasan ang sobrang babang odds
                if decimal_odds < MIN_ODDS:
                    continue

                implied_prob = 1 / decimal_odds

                cache_key = f"{player_name}_{stat_col}_{line}"
                if cache_key not in stats_cache:
                    stats_cache[cache_key] = get_player_prop_hit_rate(
                        player_name, stat_col, line, LAST_N_GAMES
                    )

                stat_info = stats_cache[cache_key]
                if not stat_info:
                    continue

                # Focus sa mataas na winning chance (Hit Rate >= 70%)
                if stat_info["hit_rate"] >= MIN_HIT_RATE:
                    edge = stat_info["hit_rate"] - implied_prob
                    all_picks.append({
                        "Matchup": matchup,
                        "Player": player_name,
                        "Prop": f"Over {line} {stat_col}",
                        "Odds": decimal_odds,
                        "Min": f"{stat_info['min_avg']}m (L3: {stat_info['min_last3']}m)",
                        "Avg": stat_info["avg"],
                        "HitRateNum": stat_info["hit_rate"],
                        "Hit": f"{stat_info['hit_rate']*100:.0f}% ({stat_info['record']})",
                        "Edge": round(edge * 100, 1)
                    })

    if not all_picks:
        send_telegram_message(
            f"🏀 *NBA Daily Parlay Bot*\nNa-scan ang {len(games_to_process)} laro ngayon pero walang nakitang player props na may {int(MIN_HIT_RATE*100)}%+ hit rate.\n_(API Credits Left: {remaining_quota})_"
        )
        return

    # I-sort mula sa pinakamataas na Winning Chance (Hit Rate), tapos Edge
    df = pd.DataFrame(all_picks).sort_values(by=["HitRateNum", "Edge"], ascending=[False, False])
    parlay_legs = df.drop_duplicates(subset=["Player"]).head(MAX_LEGS)

    total_odds = 1.0
    lines = [
        f"🏀 *TODAY'S HIGH WIN-RATE NBA PARLAY*",
        f"📅 _Scanned {len(games_to_process)} of {len(todays_events)} games today_",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    for idx, row in enumerate(parlay_legs.itertuples(), start=1):
        total_odds *= row.Odds
        edge_label = f"+{row.Edge}%" if row.Edge >= 0 else f"{row.Edge}%"
        lines.append(
            f"*{idx}. {row.Player}* ({row.Matchup})\n"
            f"   🎯 Pick: `{row.Prop}` (@ *{row.Odds}*)\n"
            f"   📊 Win Chance: *{row.Hit}* | L10 Avg: {row.Avg}\n"
            f"   ⏱ Mins: {row.Min} | Edge: `{edge_label}`"
        )

    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━",
        f"🔥 *Combined Odds:* `{total_odds:.2f}x`",
        f"💵 *P100 Payout:* `P{100 * total_odds:.2f}`",
        f"📡 _Free API Credits Left: {remaining_quota}_"
    ])

    send_telegram_message("\n".join(lines))

if __name__ == "__main__":
    run_nba_parlay_bot()
    
