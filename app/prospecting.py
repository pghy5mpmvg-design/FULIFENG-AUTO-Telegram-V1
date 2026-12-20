import hashlib
import re
from urllib.parse import urlparse

import httpx


CITY_NAMES = (
    'Москва', 'Санкт-Петербург', 'Владивосток', 'Новосибирск', 'Екатеринбург',
    'Казань', 'Краснодар', 'Иркутск', 'Хабаровск', 'Уссурийск', 'Дальнереченск',
    'Тюмень', 'Самара', 'Ростов-на-Дону', 'Нижний Новгород'
)


def _clean_public_excerpt(value):
    text = (value or '')[:3000]
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[контакт скрыт]', text)
    text = re.sub(r'(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)', '[телефон скрыт]', text)
    text = re.sub(r'(?<!\w)@[A-Za-z][A-Za-z0-9_]{4,31}', '[аккаунт скрыт]', text)
    return text[:1800]


def _candidate(result, prospect_type):
    title = (result.get('title') or '').strip()[:250]
    url = (result.get('url') or '').strip()
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return None
    domain = parsed.netloc.lower().removeprefix('www.')
    content = _clean_public_excerpt(result.get('content') or '')
    combined = (title + ' ' + content).casefold()
    city = next((city for city in CITY_NAMES if city.casefold() in combined), '')
    signals = [
        (25, r'автодилер|автосалон|дилер|дилерск'),
        (25, r'импорт[её]р|импорт автомобил|поставк.*автомоб'),
        (20, r'из китая|китайск.*автомоб|авто из кнр'),
        (15, r'опт|парт[иия]|автопарк|юридическ.*лиц'),
        (10, r'купить|заказ|подбор|поставщик|компан'),
    ]
    score = min(100, 15 + sum(points for points, pattern in signals if re.search(pattern, combined)))
    grade = 'A' if score >= 75 else ('B' if score >= 55 else ('C' if score >= 35 else 'D'))
    normalized = re.sub(r'[^a-zа-я0-9]+', ' ', title.casefold()).strip()
    identity = domain if domain not in ('t.me', 'vk.com', 'youtube.com', 'rutube.ru') else normalized
    dedupe_key = hashlib.sha256((prospect_type + '|' + identity).encode('utf-8')).hexdigest()
    return {
        'dedupe_key': dedupe_key,
        'name': title or domain,
        'prospect_type': prospect_type,
        'city': city,
        'website': domain,
        'source_url': url[:1000],
        'source_excerpt': content,
        'summary': content[:500],
        'score': score,
        'grade': grade,
    }


async def search_public_prospects(api_key, limit=20):
    limit = max(1, min(20, int(limit)))
    searches = [
        ('dealer_importer', 'Россия автодилер импортёр автомобилей из Китая компания дилер поставки официальный сайт'),
        ('buyer_demand', 'Россия публичный запрос компании подбор заказ поставка автомобиля из Китая для автопарка или бизнеса'),
    ]
    candidates, seen = [], set()
    credits = 0
    async with httpx.AsyncClient(timeout=35) as client:
        for prospect_type, query in searches:
            remaining = limit - len(candidates)
            if remaining <= 0:
                break
            response = await client.post(
                'https://api.tavily.com/search',
                headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
                json={
                    'query': query,
                    'search_depth': 'basic',
                    'topic': 'general',
                    'max_results': min(10, remaining),
                    'include_answer': False,
                    'include_raw_content': False,
                    'language': 'ru',
                    'filter_by_language': True,
                    'safe_search': True,
                    'include_usage': True,
                },
            )
            if response.status_code >= 400:
                raise RuntimeError(f'Tavily HTTP {response.status_code}')
            payload = response.json()
            credits += int((payload.get('usage') or {}).get('credits') or 0)
            for result in payload.get('results') or []:
                item = _candidate(result, prospect_type)
                if item and item['dedupe_key'] not in seen:
                    seen.add(item['dedupe_key'])
                    candidates.append(item)
                if len(candidates) >= limit:
                    break
    return candidates, credits
