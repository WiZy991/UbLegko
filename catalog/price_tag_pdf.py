"""PDF-лист ценников в тех же миллиметрах, что и страница печати."""

from pathlib import Path

from django.http import HttpResponse
from fpdf import FPDF
from fpdf.drawing_primitives import Transform

from .price_tags import _ean13_bits

_FONT_DIR = Path(__file__).resolve().parent.parent / 'static' / 'admin' / 'fonts' / 'ttf'

TAG_W = 58.0
TAG_H = 38.0
# Принтер уменьшает лист примерно до 56×36 мм. В файле ценник чуть крупнее,
# чтобы на бумаге вышло 58×38 мм.
PRINT_SCALE = 58.0 / 56.0
PAD_X = 1.3
PAD_T = 1.1
PAD_B = 0.7
PAGE_X = 9.8
PAGE_Y = 9.8
GAP = 1.0
COLS = 3
ROWS = 7
BARCODE_W = 26.0
BARCODE_H = 4.0
BADGE_W = 22.0
BADGE_H = 9.0
# Поля внутри ценника не зависят от того, есть ли акция, код или штрихкод.
NAME_H = 8.2
MID_H = 10.8
PRICE_H = 10.0
FOOT_H = 7.2
OLD_COL = 16.2


def _pt(points: float) -> float:
    return points * 25.4 / 72.0


def _lines(pdf, text: str, width: float, max_lines: int) -> list[str]:
    words = (text or '').split()
    if not words or max_lines <= 0 or width <= 1:
        return []
    lines: list[str] = []
    current = ''
    for word in words:
        if pdf.get_string_width(word) > width:
            if current:
                lines.append(current)
                current = ''
                if len(lines) >= max_lines:
                    break
            chunk = ''
            for char in word:
                if pdf.get_string_width(chunk + char) <= width:
                    chunk += char
                    continue
                if chunk:
                    lines.append(chunk)
                chunk = char
                if len(lines) >= max_lines:
                    chunk = ''
                    break
            current = chunk
            if len(lines) >= max_lines:
                break
            continue
        trial = word if not current else f'{current} {word}'
        if pdf.get_string_width(trial) <= width:
            current = trial
            continue
        lines.append(current)
        current = word
        if len(lines) >= max_lines:
            current = ''
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _write(pdf, x, y, width, height, text, align='L'):
    pdf.set_xy(x, y)
    pdf.cell(width, height, text or '', align=align)


def _prepare(pdf: FPDF) -> None:
    pdf.add_font('Roboto', '', str(_FONT_DIR / 'roboto-regular.ttf'))
    pdf.add_font('Roboto', 'B', str(_FONT_DIR / 'roboto-bold.ttf'))
    pdf.add_font('Fjalla', '', str(_FONT_DIR / 'fjalla.ttf'))
    pdf.add_font('PTSans', 'B', str(_FONT_DIR / 'ptsans-bold.ttf'))
    pdf.set_auto_page_break(False)
    pdf.set_margin(0)


def _draw_badge(pdf, x, y):
    raw = ((0, 0), (122, 0), (148, 21), (122, 42), (0, 42))
    points = [(x + px / 148 * BADGE_W, y + py / 42 * BADGE_H) for px, py in raw]
    pdf.set_fill_color(225, 6, 0)
    pdf.polygon(points, style='F')
    label = 'АКЦИЯ!'
    pdf.set_font('PTSans', 'B', 17)
    pdf.set_text_color(255, 225, 0)
    body_w = BADGE_W * 122 / 148
    text_w = pdf.get_string_width(label)
    text_h = _pt(17)
    pdf.set_xy(x + max(0.3, (body_w - text_w) / 2), y + (BADGE_H - text_h) / 2)
    pdf.cell(text_w, text_h, label)
    pdf.set_text_color(0, 0, 0)


def _draw_price(pdf, left, right, top, tag):
    rubles = str(tag.get('rubles') or '0')
    kopecks = str(tag.get('kopecks') or '00')
    rub_size = 20 if len(rubles) >= 5 else 30
    pdf.set_font('Fjalla', '', 11)
    kop_w = max(4.6, pdf.get_string_width(kopecks) + 0.3)
    pdf.set_font('Roboto', '', 7.5)
    col_w = max(kop_w, pdf.get_string_width('руб.'))
    pdf.set_char_spacing(-0.03 * _pt(rub_size))
    pdf.set_font('Fjalla', '', rub_size)
    rub_w = pdf.get_string_width(rubles)
    pdf.set_char_spacing(0)
    gap = 1.5
    block_w = rub_w + gap + col_w
    block_x = max(left, right - block_w)
    rub_h = _pt(rub_size) * 0.78
    pdf.set_char_spacing(-0.03 * _pt(rub_size))
    pdf.set_font('Fjalla', '', rub_size)
    _write(pdf, block_x, top, rub_w, rub_h, rubles)
    pdf.set_char_spacing(0)
    kop_x = block_x + rub_w + gap
    pdf.set_font('Fjalla', '', 11)
    _write(pdf, kop_x, top + 0.1, col_w, _pt(11) * 0.9, kopecks, align='C')
    line_y = top + 0.1 + _pt(11) * 0.9
    pdf.set_draw_color(17, 17, 17)
    pdf.set_line_width(0.28)
    pdf.line(kop_x + (col_w - kop_w) / 2, line_y, kop_x + (col_w + kop_w) / 2, line_y)
    pdf.set_font('Roboto', '', 7.5)
    _write(pdf, kop_x, line_y + 0.15, col_w, _pt(7.5) * 1.05, 'руб.', align='C')


def _draw_old_price(pdf, right, top, tag) -> float:
    pdf.set_font('Roboto', '', 6.5)
    label = 'Старая цена:'
    label_w = max(16.0, pdf.get_string_width(label) + 0.2)
    label_h = _pt(6.5) * 1.05
    _write(pdf, right - label_w, top, label_w, label_h, label, align='R')

    # Глифы Fjalla сидят выше ячейки, поэтому зазор больше, чем на странице.
    y = top + label_h + 1.2
    old_rubles = str(tag.get('old_rubles') or '')
    old_kopecks = str(tag.get('old_kopecks') or '')
    pdf.set_font('Fjalla', '', 11)
    rub_h = _pt(11) * 0.85
    rub_w = pdf.get_string_width(old_rubles)
    pdf.set_font('Fjalla', '', 5.5)
    kop_w = pdf.get_string_width(old_kopecks)
    total = rub_w + kop_w
    x = right - total

    pdf.set_font('Fjalla', '', 11)
    _write(pdf, x, y, rub_w, rub_h, old_rubles)
    pdf.set_font('Fjalla', '', 5.5)
    _write(pdf, x + rub_w, y + 0.05, kop_w, _pt(5.5), old_kopecks)

    mid = y + rub_h * 0.24
    rise = total * 0.14
    pdf.set_draw_color(225, 6, 0)
    pdf.set_line_width(0.35)
    pdf.line(x - 0.2, mid + rise / 2, x + total + 0.45, mid - rise / 2)
    pdf.set_draw_color(17, 17, 17)

    pdf.set_font('Roboto', '', 5)
    _write(pdf, right - label_w, y + rub_h * 0.8, label_w, _pt(5), 'руб.', align='R')
    return label_w


def _draw_barcode(pdf, x, y, bits: str):
    pdf.set_fill_color(17, 17, 17)
    module = BARCODE_W / len(bits)
    index = 0
    while index < len(bits):
        if bits[index] != '1':
            index += 1
            continue
        start = index
        while index < len(bits) and bits[index] == '1':
            index += 1
        pdf.rect(x + start * module, y, (index - start) * module, BARCODE_H, style='F')


def _text_fits(text: str, lines: list[str], max_lines: int) -> bool:
    source = (text or '').split()
    if not source:
        return True
    used = ' '.join(lines).split()
    if used == source:
        return True
    return len(lines) >= max_lines and ''.join(used) == ''.join(source)


def _desc_layout(pdf, text: str, width: float, box_h: float, preferred: float):
    sizes = []
    size = float(preferred or 8)
    while size >= 6.2 - 0.01:
        sizes.append(round(size, 2))
        size -= 0.4
    if not sizes:
        sizes = [6.2]
    chosen = sizes[-1]
    lines: list[str] = []
    line_h = _pt(chosen) * 1.08
    for candidate in sizes:
        pdf.set_font('Roboto', '', candidate)
        natural = _pt(candidate) * 1.08
        max_lines = max(1, int((box_h + 0.15) / natural))
        wrapped = _lines(pdf, text, width, max_lines)
        if not _text_fits(text, wrapped, max_lines):
            continue
        if len(wrapped) * natural > box_h + 0.2:
            continue
        chosen = candidate
        lines = wrapped
        line_h = natural
        break
    else:
        pdf.set_font('Roboto', '', chosen)
        natural = _pt(chosen) * 1.08
        max_lines = max(1, int((box_h + 0.15) / natural))
        lines = _lines(pdf, text, width, max_lines)
        line_h = natural
    return chosen, lines, line_h


def _draw_tag(pdf, ox, oy, tag: dict):
    pdf.set_fill_color(255, 255, 255)
    pdf.rect(ox, oy, TAG_W, TAG_H, style='F')
    pdf.set_draw_color(34, 34, 34)
    pdf.set_line_width(0.2)
    pdf.set_dash_pattern(dash=0.35, gap=0.35)
    pdf.rect(ox, oy, TAG_W, TAG_H)
    pdf.set_dash_pattern(0)
    pdf.set_text_color(0, 0, 0)

    left = ox + PAD_X
    right = ox + TAG_W - PAD_X
    inner_w = right - left
    bottom = oy + TAG_H - PAD_B
    name_top = oy + PAD_T
    price_top = name_top + NAME_H + MID_H
    foot_top = price_top + PRICE_H

    pdf.set_font('Roboto', '', 5.5)
    printed_on = tag.get('printed_on') or ''
    date_w = pdf.get_string_width(printed_on) + 0.4
    _write(pdf, right - date_w, name_top, date_w, _pt(5.5) * 1.1, printed_on, align='R')

    pdf.set_font('Roboto', 'B', 11)
    name_w = max(8.0, inner_w - date_w - 0.8)
    if tag.get('promo'):
        name_w = min(name_w, inner_w - 18.0)
    name_h = _pt(11) * 1.05
    name_lines = _lines(pdf, tag.get('name') or '', name_w, 2)
    for index, line in enumerate(name_lines):
        _write(pdf, left, name_top + index * name_h, name_w, name_h, line)
    # Описание начинается сразу под фактическим названием, а не под пустой второй строкой.
    desc_top = name_top + max(len(name_lines), 1) * name_h + 0.2

    # Старая цена стоит под датой, отдельно от блока описания.
    old_right = right - 0.4
    meta_right = right + 1.15
    if tag.get('promo'):
        _draw_old_price(pdf, old_right, name_top + _pt(5.5) * 1.1 + 0.2, tag)
    desc_w = max(8.0, inner_w - (17.0 if tag.get('promo') else 0.0))
    size, desc_lines, desc_h = _desc_layout(
        pdf,
        tag.get('description') or '',
        desc_w,
        max(4.0, price_top - desc_top),
        8.4,
    )
    pdf.set_font('Roboto', '', size)
    for index, line in enumerate(desc_lines):
        y = desc_top + index * desc_h
        if y + _pt(size) > price_top - 0.2:
            break
        _write(pdf, left, y, desc_w, desc_h, line)

    badge_x = ox + 0.2
    price_y = price_top + max(0.0, (PRICE_H - BADGE_H) / 2)
    if tag.get('promo'):
        _draw_badge(pdf, badge_x, price_y)
    _draw_price(pdf, badge_x + BADGE_W + 0.6, right, price_y + 0.15, tag)

    meta_w = 22.0
    meta_x = meta_right - meta_w
    meta_lines = [('Цена за: ' + (tag.get('unit') or 'шт'), 'B', 7.0)]
    if tag.get('country'):
        meta_lines.append((tag['country'], '', 5.6))
    if tag.get('company'):
        meta_lines.append((tag['company'], '', 5.6))
    meta_heights = [
        _pt(size) * (1.05 if style == 'B' else 1.12)
        for _text, style, size in meta_lines
    ]
    meta_y = bottom - sum(meta_heights)
    for (text, style, size), height in zip(meta_lines, meta_heights):
        pdf.set_font('Roboto', style, size)
        _write(pdf, meta_x, meta_y, meta_w, height, text, align='R')
        meta_y += height

    sku_h = _pt(6) * 1.1
    pdf.set_font('Roboto', '', 6)
    _write(pdf, left, foot_top, max(4.0, meta_x - left - 0.6), sku_h, 'Код: ' + (tag.get('sku') or ''))
    bits = _ean13_bits(tag.get('barcode') or '')
    if bits:
        _draw_barcode(pdf, left, foot_top + sku_h + 0.25, bits)


def build_price_tags_pdf(tags: list[dict]) -> bytes:
    pdf = FPDF(orientation='P', unit='mm', format='A4')
    _prepare(pdf)
    pdf.set_title('Ценники')
    if not tags:
        pdf.add_page()
        pdf.set_font('Roboto', '', 14)
        _write(pdf, 15, 20, 180, 8, 'Товары не выбраны.')
        return bytes(pdf.output())
    per_page = COLS * ROWS
    for index, tag in enumerate(tags):
        slot = index % per_page
        if slot == 0:
            pdf.add_page()
        col = slot % COLS
        row = slot // COLS
        with pdf.transform(Transform.scaling(PRINT_SCALE)):
            _draw_tag(
                pdf,
                PAGE_X + col * (TAG_W + GAP),
                PAGE_Y + row * (TAG_H + GAP),
                tag,
            )
    return bytes(pdf.output())


def render_price_tags_pdf(tags: list[dict]) -> HttpResponse:
    try:
        payload = build_price_tags_pdf(tags)
    except ModuleNotFoundError:
        return HttpResponse(
            'Не удалось собрать PDF: на сервере не установлена библиотека fpdf2. '
            'В каталоге проекта выполните pip install -r requirements.txt и перезапустите сайт.',
            content_type='text/plain; charset=utf-8',
        )
    except Exception as exc:
        return HttpResponse(
            f'Не удалось собрать PDF: {exc}',
            content_type='text/plain; charset=utf-8',
        )
    response = HttpResponse(payload, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="cenniki.pdf"'
    return response
