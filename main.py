import argparse
import json
import os
import re
import subprocess
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / 'config.json').read_text())
HISTORY = ROOT / 'seen_games.json'
STORES = {'steam', 'epic games', 'epic games store', 'gog', 'gog.com', 'ubisoft', 'ubisoft connect', 'uplay', 'origin', 'ea app', 'battle.net', 'battlenet', 'itch.io', 'itchio', 'drm-free'}
EXCLUDED = re.compile(r'free weekend|free trial|play for free (?:until|this weekend)|free.to.play|\bdemo\b|\bplaytest\b|\bbeta access\b|prime gaming|amazon prime|game pass|subscription|\bdlc\b|in.game loot|\bcontest\b|\braffle\b|\bsweepstakes\b|chance to win|\bdiscount code\b', re.I)
SUFFIX = re.compile(r'\s*(?:[-–:]\s*)?(?:\b(?:free game|game key|steam key|key)\s+)?\b(?:giveaway|free to keep|free game|free download|freebie)\s*[!\.]*\s*$', re.I)
STORE_SUFFIX = re.compile(r'\s*\((?:steam|epic(?: games(?: store)?)?|gog(?:\.com)?|pc|drm.free|ubisoft(?: connect)?|uplay|origin|ea app|battle\.?net|itch\.?io|indie\s*gala|stove)\)\s*$', re.I)
STEAM_ID = re.compile(r'https?://store\.steampowered\.com/app/(\d+)(?:/|$|\?)', re.I)
SESSION = requests.Session()
SESSION.headers['User-Agent'] = 'PersonalFreeGameAlerts/1.0'


def norm(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.casefold()) if c.isalnum())


def clean_title(title):
    previous = None
    while title != previous:
        previous = title
        title = STORE_SUFFIX.sub('', SUFFIX.sub('', title)).strip(' -–:')
    return title


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def safe_url(value):
    if not isinstance(value, str):
        return None
    p = urlparse(value)
    return value if p.scheme == 'https' and p.hostname and not p.username and not p.password else None


def api(method, url, **kwargs):
    # Do not emit HTTP exceptions containing secrets (webhook URL/token).
    try:
        response = SESSION.request(method, url, timeout=20, **kwargs)
    except requests.RequestException:
        raise RuntimeError('Network request failed: ' + (urlparse(url).hostname or 'unknown host')) from None
    if not response.ok:
        raise RuntimeError(f'HTTP {response.status_code} from {urlparse(url).hostname}')
    return response


def read_json(method, url, **kwargs):
    """Retry read-only API calls; never use this for Discord delivery."""
    host = urlparse(url).hostname
    for attempt in range(3):
        try:
            response = api(method, url, **kwargs)
            try:
                return response.json()
            except ValueError:
                raise RuntimeError(f'Non-JSON response from {host} (HTTP {response.status_code})') from None
        except RuntimeError as exc:
            transient = (str(exc).startswith(('Non-JSON response', 'Network request failed', 'HTTP 429 ', 'HTTP 5')))
            if not transient or attempt == 2:
                raise
            print(f'Retrying lookup at {host} ({attempt + 1}/2)', flush=True)
            time.sleep(2 ** attempt)


def feed():
    r = api('GET', 'https://www.gamerpower.com/api/giveaways', params={'type': 'game'})
    if r.status_code == 201:
        return []
    data = r.json()
    if not isinstance(data, list):
        raise RuntimeError('Unexpected giveaway feed format')
    return data


def eligible(item):
    platforms = {p.strip().casefold() for p in item.get('platforms', '').split(',')}
    if not platforms.intersection(STORES | {'pc'}):
        return False
    if item.get('type', '').casefold() != 'game' or item.get('status', '').casefold() not in {'active', ''}:
        return False
    text = ' '.join(str(item.get(k, '')) for k in ('title', 'description', 'instructions'))
    if EXCLUDED.search(text):
        return False
    # Positive advertised retail value is mandatory; unknown prices are skipped.
    worth = str(item.get('worth', ''))
    m = re.fullmatch(r'\$\s*([\d,]+(?:\.\d{1,2})?)', worth.strip())
    if not m or float(m.group(1).replace(',', '')) <= 0:
        return False
    # Avoid announcing offers explicitly identified as expired by the provider.
    return bool(item.get('id') and safe_url(item.get('open_giveaway_url') or item.get('gamerpower_url')))


class IGDB:
    def __init__(self):
        client = os.environ['IGDB_CLIENT_ID']
        secret = os.environ['IGDB_CLIENT_SECRET']
        token = api('POST', 'https://id.twitch.tv/oauth2/token', data={'client_id': client, 'client_secret': secret, 'grant_type': 'client_credentials'}).json()['access_token']
        self.headers = {'Client-ID': client, 'Authorization': 'Bearer ' + token, 'Content-Type': 'text/plain'}

    def query(self, endpoint, body):
        time.sleep(0.30)  # IGDB allows four requests per second.
        return read_json('POST', 'https://api.igdb.com/v4/' + endpoint, headers=self.headers, data=body.encode())

    def match(self, title):
        fields = 'id,name,url,category,alternative_names.name,genres.name,summary,rating,rating_count,cover.image_id,platforms.name,game_type.type,version_parent,parent_game,external_games.url'
        query = f'search {json.dumps(title, ensure_ascii=False)}; fields {fields}; limit 50;'
        games = self.query('games', query)
        matches = []
        for game in games:
            names = [game['name']] + [a['name'] for a in game.get('alternative_names', []) if a.get('name')]
            if norm(title) not in {norm(n) for n in names}:
                continue
            platforms = {p.get('name', '').casefold() for p in game.get('platforms', [])}
            if not platforms.intersection({'pc (microsoft windows)', 'linux', 'mac', 'dos', 'windows'}):
                continue
            kind = norm(game.get('game_type', {}).get('type', ''))
            allowed = {'maingame', 'remake', 'remaster', 'standaloneexpansion', 'expandedgame', 'port'}
            if (kind not in allowed if kind else game.get('category') not in {0, 4, 8, 9, 10, 11}) or game.get('version_parent'):
                continue
            matches.append(game)
        # Never guess between two distinct games with the same title.
        return matches[0] if len(matches) == 1 else None


def score(game):
    steam_ids = {m.group(1) for ext in game.get('external_games', []) if (m := STEAM_ID.search(ext.get('url', '')))}
    if len(steam_ids) == 1:
        app = next(iter(steam_ids))
        data = read_json('GET', 'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/', params={'input_json': json.dumps({'appid': int(app), 'filter': 0, 'day_range': 0, 'languages': ['all'], 'review_type': 0, 'purchase_type': 1, 'num_per_page': 1})})
        if not isinstance(data, dict):
            raise RuntimeError('Unexpected Steam review response')
        # Steam Web API service responses may wrap the result in response.
        data = data.get('response', data)
        if not isinstance(data, dict) or not isinstance(data.get('query_summary'), dict):
            raise RuntimeError('Steam review summary missing')
        q = data['query_summary']
        if 'total_reviews' not in q or 'total_positive' not in q:
            raise RuntimeError('Steam review totals missing')
        count = int(q['total_reviews'])
        positive = int(q['total_positive'])
        if count < 0 or not 0 <= positive <= count:
            raise RuntimeError('Invalid Steam review totals')
        if count >= CONFIG['minimum_steam_reviews'] and count > 0:
            return 100 * positive / count, count, 'Steam user reviews', f'https://store.steampowered.com/app/{app}/'
    count = int(game.get('rating_count') or 0)
    if count >= CONFIG['minimum_igdb_ratings'] and game.get('rating') is not None:
        return float(game['rating']), count, 'IGDB user rating', safe_url(game.get('url')) or 'https://www.igdb.com/'
    return None


def read_history():
    data = json.loads(HISTORY.read_text())
    if not isinstance(data, dict) or not isinstance(data.get('games'), dict):
        raise RuntimeError('History invalid: refusing to send alerts')
    return data


def is_seen(history, item, game=None):
    title = norm(clean_title(item['title']))
    names = {title}
    if game:
        names.add(norm(game['name']))
        names.update(norm(a['name']) for a in game.get('alternative_names', []) if a.get('name'))
        if str(game['id']) in history['games']:
            return True
    return any(str(item['id']) == str(entry.get('giveaway_id')) or names.intersection(entry.get('names', [])) for entry in history['games'].values())


def persist(history, message):
    HISTORY.write_text(json.dumps(history, indent=2, ensure_ascii=False) + '\n')
    # No Discord message is attempted unless the reservation is durably pushed.
    for args in (['git', 'add', 'seen_games.json'], ['git', 'commit', '-m', message], ['git', 'push', 'origin', 'HEAD:main']):
        subprocess.run(args, cwd=ROOT, check=True)


def claim_link(item):
    # Prefer an explicit storefront URL if the provider supplies one.
    for key in ('store_url', 'claim_url', 'url'):
        value = safe_url(item.get(key))
        if value and urlparse(value).hostname in {'store.steampowered.com', 'store.epicgames.com', 'www.gog.com', 'gog.com', 'store.ubisoft.com', 'www.ea.com', 'shop.battle.net'}:
            return value
    return safe_url(item.get('open_giveaway_url')) or safe_url(item.get('gamerpower_url'))


def discord(payload):
    url = os.environ['DISCORD_WEBHOOK_URL']
    if urlparse(url).hostname not in {'discord.com', 'discordapp.com'} or not safe_url(url):
        raise RuntimeError('Invalid Discord webhook host')
    return api('POST', url, params={'wait': 'true'}, json=payload).json()


def payload(item, game, rating):
    value, count, source, rating_url = rating
    genres = ', '.join(g['name'] for g in game.get('genres', []) if g.get('name'))
    link = claim_link(item)
    end = item.get('end_date') or 'Unknown'
    if str(end).upper() == 'N/A':
        end = 'Not announced'
    else:
        end = str(end) + ' (as listed by provider)'
    fields = [
        {'name': 'Rating', 'value': f'[{value:.2f}%]({rating_url}) · {count:,} ratings ({source})', 'inline': True},
        {'name': 'Platform', 'value': item['platforms'][:500], 'inline': True},
        {'name': 'Original price', 'value': f'~~{item["worth"]}~~ **FREE**', 'inline': True},
        {'name': 'Genres', 'value': genres[:1000], 'inline': False},
        {'name': 'Claim by', 'value': end[:500], 'inline': False},
        {'name': 'Get the game', 'value': f'[Claim game]({link})', 'inline': False},
    ]
    embed = {'title': '🎮 ' + game['name'][:240] + ' — FREE', 'url': link, 'description': (game.get('summary') or item.get('description') or 'Full game giveaway.')[:1000], 'color': 0x23A55A, 'fields': fields, 'footer': {'text': 'Game metadata: IGDB • Giveaway information: GamerPower'}, 'timestamp': utc_now()}
    cover = game.get('cover', {}).get('image_id')
    image = f'https://images.igdb.com/igdb/image/upload/t_cover_big/{cover}.jpg' if cover else safe_url(item.get('image'))
    if image:
        embed['image'] = {'url': image}
    return {'content': 'Free game offer • Source: <https://www.gamerpower.com/>', 'embeds': [embed], 'allowed_mentions': {'parse': []}}


def run(mode):
    if mode == 'test':
        discord({'content': '✅ Free Game Alerts: Discord webhook test successful. This is not a giveaway.', 'allowed_mentions': {'parse': []}})
        return
    history = read_history()
    items = feed()
    print(f'Feed returned {len(items)} offers', flush=True)
    igdb = IGDB() if mode == 'dry-run' else None
    if igdb is not None:
        print('IGDB authentication successful', flush=True)
    failed = False
    for item in items:
        if not eligible(item) or is_seen(history, item):
            continue
        title = clean_title(item['title'])
        try:
            if igdb is None:
                igdb = IGDB()
            game = igdb.match(title)
            if not game:
                print(f'Skip: no unambiguous PC game match: {title}', flush=True)
                continue
            if is_seen(history, item, game):
                print(f'Skip duplicate: {title}', flush=True)
                continue
            if not game.get('genres'):
                print(f'Skip: missing genres: {title}', flush=True)
                continue
            rating = score(game)
            if rating is None or rating[0] < CONFIG['minimum_rating']:
                print(f'Skip: insufficient rating: {title}', flush=True)
                continue
            message = payload(item, game, rating)
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            print(f'Lookup failed for {title}: {detail}', flush=True)
            failed = True
            continue
        print(f'Qualified: {game["name"]} ({rating[0]:.2f}%)', flush=True)
        if mode == 'dry-run':
            continue
        names = {norm(title), norm(game['name'])}
        names.update(norm(a['name']) for a in game.get('alternative_names', []) if a.get('name'))
        entry = {'title': game['name'], 'names': sorted(names), 'giveaway_id': item['id'], 'status': 'reserved', 'reserved_at': utc_now()}
        history['games'][str(game['id'])] = entry
        persist(history, f'Reserve giveaway {game["id"]}')
        try:
            result = discord(message)
        except (RuntimeError, ValueError):
            # Ambiguous outcome: do not retry automatically; inspect channel first.
            print(f'Alert uncertain: {game["name"]}. Reservation retained.', flush=True)
            raise
        entry.update(status='sent', discord_message_id=result['id'], sent_at=utc_now())
        persist(history, f'Confirm giveaway {game["id"]}')
    if failed:
        raise RuntimeError('One or more lookups failed; see logs. Unreserved games can be retried next run.')
    if mode == 'live':
        # Periodic real repository state update, even in quiet weeks.
        week = datetime.now(timezone.utc).strftime('%G-W%V')
        if history.get('last_successful_week') != week:
            history['last_successful_week'] = week
            persist(history, 'Record weekly successful giveaway check')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=['live', 'dry-run', 'test'], default='dry-run')
    run(parser.parse_args().mode)
