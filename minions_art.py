"""Deterministic, dependency-free terminal art and reflected laptop lighting."""

from functools import lru_cache
import math
import os
import sys

ASCII_RAMP = ' .:-=+*#%@'
# Account for the taller character cells in Codex's terminal font.
CELL_ASPECT = 0.45

# Sampled from the supplied wordmark; two square texture rows per terminal cell.
TITLE_TEXTURE = r"""
    %%%   %%%              %%%              %%%        %%%      %%%%%%
  %%%%%%%%%%%%%*++%%%%++*%%%%%%%*  %%%%+ @%%%%%%%    %%%%%%%#*+#%%%%%%%
 %%%%%%%%%%%%%%%+=%%%%+=%%%%%%%%%+*%%%%=#%%%%%%%%% +%%%%%%%%%++%%%%%%%%
@%%%%%%%%%%%%%%%*:%%%%=+%%%%%%%%%*+%%%%=%%%%%%%%%%**%%%%%%%%%**%%%*:+%
@%%%#*%%%%%*#%%%#.%%%%=*%%%%*#%%%*=%%%%+%%%%++#%%%%*%%%%*%%%%#+%%%%#*
%%%%+=*%%%#=:%%%%.%%%%=#%%%*:=%%%*:%%%%*%%%+=::%%%%*%%%+:+%%%#:%%%%%%%
%%%%=:*%%%*::%%%%.%%%%:*%%%+:=%%%*:%%%%*%%%=:..#%%%*%%%=:+%%%#.:#%%%%%%
%%%%=:+%%%*::%%%%.%%%%:*%%%+:=%%%*:%%%%+%%%#:.+%%%#*%%%=:=%%%#::.=#%%%%@
%%%%=:+%%%*:.%%%%.%%%%:*%%%+:=%%%*:%%%%:%%%%%%%%%%+*%%%=:=%%%#=%#=:+%%%@
%%%%=:+%%%*:.%%%%.%%%%:#%%%+::%%%#:%%%%.*%%%%%%%%#:*%%%=:=%%%%*%%%%%%%%
%%%%=:+%%%*:.%%%%.%%%%:#%%%+:=%%%#:%%%%: %%%%%%%% :*%%%*:=%%%%#%%%%%%%@
@@@%   @@@   @@@@ %@@@ %%@@   @@%% %%%%    @%@@    %@@@   %@@%  %%%%%@
""".strip('\n').splitlines()
TITLE_SHADES = '.:=+*#%@'
# Dark counter-shadows and bright front faces keep adjacent letters distinct.
TITLE_PALETTE = ((38, 25, 8), (60, 38, 8), (94, 55, 9), (133, 80, 11),
                 (179, 116, 16), (225, 165, 24), (255, 222, 49), (255, 243, 142))
SUBTITLE = 'Kevin, Stuart, and Bob doing your bidding'

def extended_characters():
    try:
        '░▒▓█●╭╮'.encode(sys.stderr.encoding or sys.getdefaultencoding())
        return os.environ.get('TERM') != 'dumb'
    except UnicodeEncodeError:
        return False

def screen_light(seconds):
    # Keep the screen lit between swells, with small, uneven content flickers.
    pulse = (1 - math.cos(2 * math.pi * seconds / 2.8)) / 2
    flicker = .06 * math.sin(2 * math.pi * 1.7 * seconds) + .025 * math.sin(2 * math.pi * 4.1 * seconds)
    return .18 + .72 * pulse + flicker


@lru_cache(maxsize=16384)
def scene_pixel(x, y):
    """Sample the crew in square design pixels, before terminal aspect correction."""
    material, base, shade = None, (0, 0, 0), 1
    glyph = None
    # Bob, Kevin and Stuart: different heights, eye counts and gazes.
    for cx, top, bottom, eye_y, eyes in ((17, 14, 40, 23, 2), (36, 4, 40, 15, 2), (55, 10, 40, 20, 1)):
        dx = (x - cx) / 9
        cap_y = max(top + 9 - y, 0, y - (bottom - 6)) / 9
        if dx * dx + cap_y * cap_y <= 1 and top <= y <= bottom:
            material, base, glyph = 'skin', (246, 194, 30), None
            shade = 0.5 + 0.5 * math.sqrt(max(0, 1 - dx * dx - cap_y * cap_y))
            # Denim bib, straps, pocket and seams.
            if y > max(bottom - 8, eye_y + 10) or (y > max(bottom - 12, eye_y + 10) and abs(x-cx) < 5):
                material, base = 'denim', (46, 103, 157)
                if abs(abs(x-cx)-4) < .6 or abs(y-(bottom-7)) < .6:
                    base = (95, 151, 186)
                if abs(x-cx) < 1 and abs(y-(bottom-5)) < 1:
                    base, glyph = (27, 45, 64), 'G'
            # Dark elastic goggle strap.
            if abs(y-eye_y) < 1.2:
                material, base = 'strap', (44, 46, 47)
            # Mouth, below the goggles and turned toward the laptop.
            if ((x-cx)/2.0)**2 + ((y-eye_y-6)/.7)**2 < 1:
                material, base, glyph = 'mouth', (45, 30, 21), '_'
        # Silver rims and white lenses stay circular in physical terminal cells.
        centers = (cx-4.2, cx+4.2) if eyes == 2 else (cx,)
        radius = 4.5 if eyes == 2 else 6
        for ex in centers:
            d = math.hypot(x-ex, y-eye_y)
            if d < radius:
                material = 'metal'
                shade = .65 + .35 * max(0, (eye_y-y)/radius)
                base = (160, 178, 187) if d > radius-.9 else (244, 242, 221)
                if d < radius-1.1:
                    material, shade = 'eye', 1
                gaze = .8 if cx < 36 else -.8 if cx > 36 else 0
                iris = math.hypot(x-ex-gaze, y-eye_y-1)
                if iris < 1.6:
                    material, base, shade = 'iris', (137, 85, 30), 1
                    if iris < 1.3:
                        base, glyph = (52, 36, 20), 'O'
        # Small black boots.
        if bottom < y < bottom+2 and 2 < abs(x-cx) < 7:
            material, base, shade = 'boot', (66, 73, 81), 1
    # Kevin's tuft and Stuart's swept hair.
    if 0 < y < 5 and min(abs(x-36), abs(x-(36-(5-y)*.65)), abs(x-(36+(5-y)*.65))) < .38:
        material, base, glyph = 'hair', (128, 130, 119), '|'
    if 8 < y < 11 and abs(((x-55)/6)**2 + ((y-11)/3)**2 - 1) < .2:
        material, base, glyph = 'hair', (96, 99, 92), '~'
    # Gloved hands resting beside the laptop.
    for hx in (23, 49):
        if ((x-hx)/2.4)**2 + ((y-35)/3)**2 < 1:
            material, base, shade = 'glove', (66, 73, 81), 1
    # We see the unlit BACK of the laptop. Exclude it from all bounced light.
    if 23 <= x <= 49 and 29 <= y <= 40:
        material, base, shade = 'laptop', (62, 70, 82), 1
        glyph = ':' if x < 24 or x > 48 else '.'
        if y < 30 or y > 39:
            base, glyph = (110, 122, 137), '-'
        if abs(x-36) < 1 and abs(y-35) < 1:
            base, glyph = (143, 153, 166), 'm'
    if 40 <= y <= 42 and 21 <= x <= 51:
        material, base, shade, glyph = 'laptop', (110, 122, 137), 1, '=' if y < 41 else '-'
    return material, base, shade, glyph


def lit_pixel(x, y, light):
    material, base, shade, glyph = scene_pixel(x, y)
    if material is None:
        return None, None
    rgb = [channel * shade for channel in base]
    if material not in ('laptop', 'hair', 'boot', 'mouth', 'iris', 'strap'):
        # Screen light reaches the lower faces first and falls off toward the crowns.
        falloff = math.exp(-((x-36)/24)**2 - ((y-30)/24)**2)
        amount = light * .55 * falloff
        rgb = [value*(1-amount) + target*amount for value, target in zip(rgb, (220, 245, 175))]
    return tuple(round(c) for c in rgb), glyph


def half_cell(top, bottom):
    if top is None:
        return ('▄', bottom, None) if bottom else (' ', None, None)
    if bottom is None:
        return '▀', top, None
    if top == bottom:
        return '█', top, top
    return '▀', top, bottom


def crew_cells(light=0, cols=72, extended=True):
    # A terminal cell is twice as tall as it is wide. Half blocks recover two
    # square samples per cell; ASCII uses the same aspect-correct silhouette.
    rows = max(1, round(cols * 42 / 72 * CELL_ASPECT))
    result = []
    for row in range(rows):
        line = []
        for column in range(cols):
            x = (column+.5)*72/cols
            if extended:
                top, _ = lit_pixel(x, (row+.25)*42/rows, light)
                bottom, _ = lit_pixel(x, (row+.75)*42/rows, light)
                line.append(half_cell(top, bottom))
            else:
                rgb, glyph = lit_pixel(x, (row+.5)*42/rows, light)
                if rgb is None:
                    line.append((' ', None, None))
                    continue
                lum = sum(c*w for c,w in zip(rgb, (.2126, .7152, .0722)))/255
                char = glyph or ASCII_RAMP[round((.18+.82*lum)*(len(ASCII_RAMP)-1))]
                line.append((char, rgb, None))
        result.append(line)
    return result


def title_pixel(col, row, cols, rows):
    samples = [TITLE_TEXTURE[y].ljust(72)[x]
               for y in range(round(row * 12 / rows), round((row+1) * 12 / rows))
               for x in range(round(col * 72 / cols), round((col+1) * 72 / cols))]
    ink = [TITLE_SHADES.index(s) for s in samples if s != ' ']
    if len(ink) < len(samples)*.35:
        return None
    return TITLE_PALETTE[round(sum(ink)/len(ink))]


def title_cells(cols=72, extended=True):
    rows = max(1, round(cols * 12 / 72 * CELL_ASPECT))
    result = []
    for row in range(rows):
        line = []
        for col in range(cols):
            if extended:
                line.append(half_cell(title_pixel(col, row*2, cols, rows*2),
                                      title_pixel(col, row*2+1, cols, rows*2)))
            else:
                rgb = title_pixel(col, row, cols, rows)
                tone = max(0, (rgb[0]-38)/217) if rgb else 0
                line.append((ASCII_RAMP[round(tone*9)], rgb, None))
        result.append(line)
    return result


def color_code(rgb, background=False):
    channel = 48 if background else 38
    # VS Code/Codex and other modern terminals accept RGB even when COLORTERM
    # is absent. Apple Terminal needs the indexed palette instead.
    truecolor = (os.environ.get('COLORTERM') in ('truecolor', '24bit')
                 or os.environ.get('TERM_PROGRAM') != 'Apple_Terminal')
    if truecolor:
        return '\033[{};2;{};{};{}m'.format(channel, *rgb)
    # Preserve color in terminals that support the 256-color palette only.
    levels = (0, 95, 135, 175, 215, 255)
    r, g, b = [min(range(6), key=lambda i: abs(levels[i]-c)) for c in rgb]
    return f'\033[{channel};5;{16+36*r+6*g+b}m'


def paint_cells(cells, columns, colored=True):
    lines = []
    for row in cells:
        line, previous = ' ' * max(0, (columns-len(row)-1)//2), None
        for char, foreground, background in row:
            codes = ((color_code(foreground) if foreground else '')
                     + (color_code(background, True) if background else '\033[49m')) if colored else ''
            if codes != previous:
                line += codes
                previous = codes
            line += char
        lines.append(line + ('\033[0m' if colored else ''))
    return lines


def header_art(light=0, columns=80, max_rows=29):
    """Keep the entire header visible, reserving room for configuration controls."""
    colored = 'NO_COLOR' not in os.environ and os.environ.get('TERM') != 'dumb'
    extended = extended_characters() and colored
    if columns <= 40 or max_rows < 10:
        return ['minions'[:max(1, columns-1)].center(max(1, columns-1)).rstrip()]
    title_width = min(columns-2, 72 if max_rows >= 23 else 48 if max_rows >= 17 else 36)
    title = title_cells(title_width, extended)
    crew_height = max_rows - len(title) - 2
    crew_width = min(columns-2, 72, int(crew_height*72/(42*CELL_ASPECT)))
    crew = crew_cells(light, crew_width, extended)
    lines = paint_cells(title, columns, colored) + [''] + paint_cells(crew, columns, colored)
    lines.append(SUBTITLE.center(max(1, columns-1)).rstrip())
    return lines


def selection_icon(selected, extended=None):
    """A two-row minion: yellow head/goggle above denim and dark feet."""
    extended = extended_characters() if extended is None else extended
    colored = 'NO_COLOR' not in os.environ and os.environ.get('TERM') != 'dumb'
    if not selected:
        return ['  ○  ' if extended else '  o  ', '     ']
    if extended and colored:
        yellow, blue, boot = (245, 203, 43), (53, 118, 177), (79, 90, 104)
        head = [half_cell(None, yellow), half_cell(yellow, yellow),
                ('◉', (234, 240, 239), yellow), half_cell(yellow, yellow), half_cell(None, yellow)]
        body = [(' ', None, None), half_cell(blue, boot), half_cell(blue, None),
                half_cell(blue, boot), (' ', None, None)]
        return paint_cells([head, body], 6)
    rows = [' ▟◉▙ ', ' ▝▦▘ '] if extended else [' [O] ', ' |=| ']
    if colored:
        rows = [color_code(rgb) + row + '\033[0m' for row, rgb in zip(rows, ((245, 203, 43), (53, 118, 177)))]
    return rows
