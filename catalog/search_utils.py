"""Варианты поискового запроса: RU/EN транслит, раскладка, поиск по описанию."""

from __future__ import annotations

import re
from django.db.models import Q

# ЙЦУКЕН <-> QWERTY (одна клавиша = один символ)
_LAYOUT_RU = "йцукенгшщзхъфывапролджэячсмитьбюё"
_LAYOUT_EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
_RU_TO_EN_LAYOUT = str.maketrans(_LAYOUT_RU + _LAYOUT_RU.upper(), _LAYOUT_EN + _LAYOUT_EN.upper())
_EN_TO_RU_LAYOUT = str.maketrans(_LAYOUT_EN + _LAYOUT_EN.upper(), _LAYOUT_RU + _LAYOUT_RU.upper())

# Транслитерация (упрощённая, для префиксного поиска брендов)
_RU_TO_LATIN = [
    ('щ', 'sch'), ('ш', 'sh'), ('ч', 'ch'), ('ж', 'zh'), ('ю', 'yu'), ('я', 'ya'),
    ('ё', 'e'), ('й', 'y'), ('ц', 'ts'), ('х', 'h'), ('ъ', ''), ('ь', ''),
    ('а', 'a'), ('б', 'b'), ('в', 'v'), ('г', 'g'), ('д', 'd'), ('е', 'e'),
    ('з', 'z'), ('и', 'i'), ('к', 'k'), ('л', 'l'), ('м', 'm'), ('н', 'n'),
    ('о', 'o'), ('п', 'p'), ('р', 'r'), ('с', 's'), ('т', 't'), ('у', 'u'),
    ('ф', 'f'), ('ы', 'y'), ('э', 'e'),
]

_LATIN_TO_RU = [
    ('sch', 'щ'), ('sh', 'ш'), ('ch', 'ч'), ('zh', 'ж'), ('yu', 'ю'), ('ya', 'я'),
    ('ts', 'ц'),
    ('a', 'а'), ('b', 'б'), ('v', 'в'), ('g', 'г'), ('d', 'д'), ('e', 'е'),
    ('z', 'з'), ('i', 'и'), ('y', 'й'), ('k', 'к'), ('l', 'л'), ('m', 'м'),
    ('n', 'н'), ('o', 'о'), ('p', 'п'), ('r', 'р'), ('s', 'с'), ('t', 'т'),
    ('u', 'у'), ('f', 'ф'), ('h', 'х'),
]

_SEARCH_FIELD = 'search_text'


def _normalize_search_blob(text: str) -> str:
    """Пробелы вместо пунктуации; края с пробелами — чтобы искать целые слова."""
    text = (text or '').casefold().replace('ё', 'е')
    # буквы/цифры/дефис оставляем, остальное — разделители слов
    text = re.sub(r'[^\w\-]+', ' ', text, flags=re.UNICODE)
    text = re.sub(r'\s+', ' ', text).strip()
    if not text:
        return ''
    return f' {text} '


def build_product_search_text(
    *,
    name: str = '',
    description: str = '',
    sku: str = '',
    country: str = '',
    short_description: str = '',  # совместимость со старыми вызовами
    category_name: str = '',
) -> str:
    """
    Нормализованный текст для поиска (название, описание, артикул, страна, категория).
    SEO-фразы сюда не кладём — иначе запросы вроде «для пола» находят весь каталог.
    """
    parts = (name, description, sku, country, short_description, category_name)
    base = ' '.join(p.strip() for p in parts if p and p.strip())
    if not base:
        return ''
    blob = _normalize_search_blob(base)
    # Дополнительно склеенный вариант без дефисов/пробелов (sr-100 → sr100)
    mashed = re.sub(r'[\s\-]+', '', blob).strip()
    if mashed and f' {mashed} ' not in blob:
        blob = f'{blob}{mashed} '
    return blob


def _transliterate_ru_to_en(text: str) -> str:
    lower = text.lower()
    out = []
    i = 0
    while i < len(lower):
        matched = False
        for src, dst in _RU_TO_LATIN:
            if lower.startswith(src, i):
                out.append(dst)
                i += len(src)
                matched = True
                break
        if not matched:
            out.append(lower[i])
            i += 1
    return ''.join(out)


def _transliterate_en_to_ru(text: str) -> str:
    lower = text.lower()
    out = []
    i = 0
    while i < len(lower):
        matched = False
        for src, dst in _LATIN_TO_RU:
            if lower.startswith(src, i):
                out.append(dst)
                i += len(src)
                matched = True
                break
        if not matched:
            out.append(lower[i])
            i += 1
    return ''.join(out)


def _hyphen_space_variants(text: str) -> list[str]:
    """
    Варианты вокруг дефиса: «sr-100» ↔ «sr -100» (как в Bahler SR -100).
    """
    text = (text or '').strip()
    if not text or ('-' not in text and ' -' not in text):
        return []
    compact = re.sub(r'\s*-\s*', '-', text)
    compact = re.sub(r'\s+', ' ', compact).strip()
    # В каталоге часто «SR -100» (пробел перед дефисом)
    spaced = compact.replace('-', ' -')
    mashed = re.sub(r'[\s\-]+', '', compact)
    out = []
    for v in (compact, spaced, mashed):
        v = v.strip()
        if v and v.casefold() != text.casefold():
            out.append(v)
    return out


def query_variants(q: str) -> list[str]:
    """Уникальные варианты запроса для RU/EN поиска."""
    q = (q or '').strip()
    if not q:
        return []
    variants = [
        q,
        q.translate(_RU_TO_EN_LAYOUT),
        q.translate(_EN_TO_RU_LAYOUT),
        _transliterate_ru_to_en(q),
        _transliterate_en_to_ru(q),
    ]
    expanded = []
    for v in variants:
        expanded.append(v)
        expanded.extend(_hyphen_space_variants(v))
    seen = set()
    result = []
    for v in expanded:
        v = v.strip()
        if not v:
            continue
        key = v.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(v)
    return result


def query_tokens(q: str) -> list[str]:
    """Слова запроса (от 2 символов)."""
    return [t for t in re.split(r'[\s,;]+', (q or '').strip()) if len(t) >= 2]


# Длинные окончания раньше коротких: «индукционной» → «индукционн», не «индукционно».
_RU_ENDINGS = (
    'иями', 'ями', 'ами', 'ого', 'его', 'ому', 'ему', 'ыми', 'ими',
    'ая', 'яя', 'ое', 'ее', 'ые', 'ие', 'ой', 'ый', 'ий', 'ою', 'ею', 'ую', 'юю',
    'ах', 'ях', 'ам', 'ям', 'ов', 'ев', 'ом', 'ем',
    'а', 'я', 'ы', 'и', 'у', 'ю', 'е', 'о',
)


def _ru_ending_stem(word: str) -> str:
    """Общий корень для плита/плиты и индукционная/индукционной."""
    w = (word or '').casefold().replace('ё', 'е')
    if len(w) < 4:
        return ''
    for ending in _RU_ENDINGS:
        if len(w) <= len(ending) + 2:
            continue
        if w.endswith(ending):
            return w[:-len(ending)]
    return ''


def stem_variants(word: str) -> list[str]:
    """Варианты слова с укороченным окончанием (пятновыводитель / пятновыводители, плита / плиты)."""
    w = (word or '').strip()
    if not w:
        return []
    stems = [w]
    if len(w) >= 6:
        stems.append(w[:-1])
    if len(w) >= 8:
        stems.append(w[:-2])
    ending_stem = _ru_ending_stem(w)
    if ending_stem:
        stems.append(ending_stem)
    seen = set()
    result = []
    for stem in stems:
        key = stem.casefold().replace('ё', 'е')
        if key in seen or len(key) < 3:
            continue
        seen.add(key)
        result.append(stem)
    return result


def name_prefix_q(variants: list[str]) -> Q:
    """Совпадение с началом названия или началом слова (по search_text с пробелами по краям)."""
    filt = Q()
    for v in variants:
        fold = v.casefold().replace('ё', 'е')
        if not fold:
            continue
        # целое слово или префикс слова после разделителя
        filt |= Q(**{f'{_SEARCH_FIELD}__contains': f' {fold}'})
    return filt


# От 3 букв — ищем как начало слова («мою»→моющего, «душ»→душевой).
# Короче — только целое слово, иначе слишком много шума.
_PREFIX_MIN_LEN = 3
# Короткие служебные/корни: префикс даёт лишнее (пол→полотенце).
_NO_AUTO_PREFIX = frozenset({
    'для', 'или', 'при', 'без', 'под', 'над', 'пол', 'все', 'это', 'как', 'чем',
})


def _term_forms(term: str) -> list[tuple[str, bool]]:
    """Список (форма, prefix_ok) для проверки вхождения в текст."""
    items: list[tuple[str, bool]] = []
    seen: set[tuple[str, bool]] = set()

    def add(form: str, prefix_ok: bool) -> None:
        form = (form or '').casefold().replace('ё', 'е')
        if len(form) < 2:
            return
        key = (form, prefix_ok)
        if key in seen:
            return
        seen.add(key)
        items.append(key)

    # Формы «пол» — чтобы «для пола» находило «для полов» / «напольных»
    fold0 = (term or '').casefold().replace('ё', 'е')
    if fold0 in {'пол', 'пола', 'полу', 'полы', 'полов', 'полом', 'поле'} or (
        fold0.startswith('пол') and len(fold0) <= 5
    ):
        for form in ('пол', 'пола', 'полу', 'полы', 'полов', 'полом', 'поле'):
            add(form, False)
        add('напольн', True)

    for variant in query_variants(term):
        stems = stem_variants(variant)
        if not stems:
            continue
        full = stems[0]
        fold = full.casefold().replace('ё', 'е')
        add(full, False)
        # Недописанное слово: «для душ» → душевой / душевых
        if len(fold) >= _PREFIX_MIN_LEN and fold not in _NO_AUTO_PREFIX:
            add(full, True)
        for stem in stems[1:]:
            add(stem, len(stem) >= 4)
    return items


def _term_in_text_q(term: str) -> Q:
    """
    Термин как целое слово или (от 3 букв) как начало слова.
    «мою» → моющего; «душ» → душевой; «пола» не внутри «ополаскиватель».
    """
    filt = Q()
    for form, prefix_ok in _term_forms(term):
        filt |= Q(**{f'{_SEARCH_FIELD}__contains': f' {form} '})
        if prefix_ok:
            filt |= Q(**{f'{_SEARCH_FIELD}__contains': f' {form}'})
    return filt


def _term_in_blob(term: str, blob: str) -> bool:
    for form, prefix_ok in _term_forms(term):
        if f' {form} ' in blob:
            return True
        if prefix_ok and f' {form}' in blob:
            return True
    return False


def product_real_search_blob(product) -> str:
    """Только реальные поля товара — без SEO из старого search_text."""
    category_name = ''
    category = getattr(product, 'category', None)
    if category is not None:
        category_name = getattr(category, 'name', '') or ''
    return build_product_search_text(
        name=getattr(product, 'name', '') or '',
        description=getattr(product, 'description', '') or '',
        sku=getattr(product, 'sku', '') or '',
        country=getattr(product, 'country', '') or '',
        category_name=category_name,
    )


def product_matches_query(product, q: str) -> bool:
    """Строгая проверка: слова запроса есть в названии/описании/категории."""
    q = (q or '').strip()
    if not q:
        return True
    blob = product_real_search_blob(product)
    if not blob.strip():
        return False
    tokens = query_tokens(q)
    if not tokens:
        variants = query_variants(q)
        if not variants:
            return False
        tokens = [variants[0]]
    # Точная фраза
    phrase = _normalize_search_blob(q)
    if phrase and phrase in blob:
        return True
    return all(_term_in_blob(token, blob) for token in tokens)


def text_search_q(q: str) -> Q:
    """
    Поиск по названию и описанию.
    Несколько слов — каждое должно встретиться как целое слово.
    """
    tokens = query_tokens(q)
    if not tokens:
        variants = query_variants(q)
        if not variants:
            return Q()
        tokens = [variants[0]]

    combined = Q()
    for token in tokens:
        combined &= _term_in_text_q(token)
    return combined


def description_search_q(q: str) -> Q:
    """Вхождение запроса в тексте товара (для подсказок) — те же правила, что у поиска."""
    return text_search_q(q)


def filter_products_by_query(qs, q: str, *, prefix_only: bool = False):
    """
    Фильтр товаров по запросу (название, описание, артикул, категория).
    После отбора по search_text всегда перепроверяем реальные поля —
    чтобы старый SEO-мусор в индексе не засорял выдачу.
    """
    q = (q or '').strip()
    variants = query_variants(q)
    if not variants:
        return qs.none() if prefix_only else qs

    # Подсказки ищут чуть шире по индексу, но оставляем только то,
    # что реально есть в названии и описании — как на странице «Найти».
    if prefix_only:
        candidates = qs.filter(name_prefix_q(variants) | text_search_q(q)).distinct()
    else:
        candidates = qs.filter(text_search_q(q)).distinct()
    matching_ids = [
        product.pk
        for product in candidates.select_related('category').iterator(chunk_size=200)
        if product_matches_query(product, q)
    ]
    if not matching_ids:
        return qs.none()
    return qs.filter(pk__in=matching_ids)


def rank_prefix_first(products, q: str):
    """Сортировка: название → краткое описание → полное описание."""
    variants = [v.casefold() for v in query_variants(q)]
    tokens = query_tokens(q) or ([q.strip()] if q.strip() else [])
    token_variants = []
    for token in tokens:
        token_variants.extend(v.casefold() for v in query_variants(token))
    if not token_variants:
        token_variants = variants

    def score(product):
        name = (product.name or '').casefold()
        desc = (product.description or '').casefold()

        for i, v in enumerate(variants):
            if name.startswith(v):
                return (0, i, name)
            if re.search(rf'(^|[\s(\-]){re.escape(v)}', name):
                return (1, i, name)
            if v in name:
                return (2, i, name)

        for i, v in enumerate(variants):
            if v in desc:
                return (3, i, name)

        for i, v in enumerate(token_variants):
            for stem in stem_variants(v):
                s = stem.casefold()
                if s in desc:
                    return (4, i, name)

        return (5, 99, name)

    return sorted(list(products), key=score)
