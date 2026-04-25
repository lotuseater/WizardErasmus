#include "app_window.h"

#include "resources.h"

#include <algorithm>
#include <array>

using namespace team_app;

void AppWindow::paintSidebarArt(HDC hdc, const RECT& rc) const {
    int width = std::max<int>(1, static_cast<int>(rc.right - rc.left));
    int height = std::max<int>(1, static_cast<int>(rc.bottom - rc.top));
    HDC mem = CreateCompatibleDC(hdc);
    HBITMAP bitmap = CreateCompatibleBitmap(hdc, width, height);
    HGDIOBJ old_bitmap = SelectObject(mem, bitmap);

    auto fill_rect = [&](int left, int top, int right, int bottom, COLORREF color) {
        RECT box{ left, top, right, bottom };
        HBRUSH brush = CreateSolidBrush(color);
        FillRect(mem, &box, brush);
        DeleteObject(brush);
    };
    auto draw_block = [&](int ox, int oy, int cell, int gx, int gy, int gw, int gh, COLORREF color) {
        fill_rect(
            ox + gx * cell,
            oy + gy * cell,
            ox + (gx + gw) * cell,
            oy + (gy + gh) * cell,
            color);
    };

    fill_rect(0, 0, width, height, RGB(8, 7, 16));
    for (int y = 0; y < height; y += 3) {
        int mix = 12 + (y * 20 / std::max(1, height));
        fill_rect(0, y, width, std::min(height, y + 3), RGB(16 + mix / 5, 10 + mix / 6, 28 + mix / 2));
    }

    std::string erasmus_status = derivedVisibleStatus("erasmus");
    std::string fenrus_status = derivedVisibleStatus("fenrus");
    const int frame3 = static_cast<int>(sidebar_art_frame_ % 3ULL);
    const int frame4 = static_cast<int>(sidebar_art_frame_ % 4ULL);
    const int frame6 = static_cast<int>(sidebar_art_frame_ % 6ULL);
    const int frame8 = static_cast<int>(sidebar_art_frame_ % 8ULL);
    const int frame12 = static_cast<int>(sidebar_art_frame_ % 12ULL);
    const int frame32 = static_cast<int>(sidebar_art_frame_ % 32ULL);
    static const int sine_table[16] = { 0, 1, 2, 3, 3, 3, 2, 1, 0, -1, -2, -3, -3, -3, -2, -1 };
    RECT stage{ 8, 8, std::max(24, width - 8), std::max(24, height - 8) };
    const int floor_y = stage.bottom - 24;

    // Tower stone wall (deep purple — Erasmus's QFG VGA tower interior)
    fill_rect(stage.left, stage.top, stage.right, stage.bottom, RGB(26, 18, 42));
    fill_rect(stage.left, stage.top, stage.right, stage.top + 2, RGB(92, 72, 126));
    fill_rect(stage.left, stage.bottom - 2, stage.right, stage.bottom, RGB(44, 30, 56));
    fill_rect(stage.left, stage.top, stage.left + 2, stage.bottom, RGB(60, 40, 86));
    fill_rect(stage.right - 2, stage.top, stage.right, stage.bottom, RGB(60, 40, 86));
    // Gold cornice under ceiling
    fill_rect(stage.left + 2, stage.top + 3, stage.right - 2, stage.top + 5, RGB(196, 152, 74));
    fill_rect(stage.left + 2, stage.top + 5, stage.right - 2, stage.top + 6, RGB(132, 98, 50));

    const int arch_top = stage.top + 8;
    const int arch_bottom = stage.bottom - 30;
    const int arch_left = stage.left + 5;
    const int arch_right = stage.right - 5;
    for (int y = arch_top; y < arch_bottom; y += 4) {
        int tone = 56 + ((y - arch_top) * 32 / std::max(1, arch_bottom - arch_top));
        fill_rect(arch_left, y, arch_right, std::min(arch_bottom, y + 4), RGB(tone, 34 + tone / 5, 92 + tone / 4));
    }
    // Masonry seams on the back wall
    for (int y = arch_top + 10; y < arch_bottom - 4; y += 10) {
        fill_rect(arch_left + 4, y, arch_right - 4, y + 1, RGB(30, 18, 54));
    }
    for (int column = 0; column < 3; ++column) {
        int cx = stage.left + 10 + column * 34;
        fill_rect(cx, arch_top + 6, cx + 5, arch_bottom + 4, RGB(78, 52, 112));
        fill_rect(cx + 5, arch_top + 6, cx + 9, arch_bottom + 4, RGB(112, 82, 150));
        // Gold pillar capital
        fill_rect(cx - 1, arch_top + 5, cx + 10, arch_top + 8, RGB(184, 140, 70));
        fill_rect(cx - 1, arch_top + 8, cx + 10, arch_top + 10, RGB(128, 92, 48));
    }

    // ==== Stained-glass starry window (night sky with moon, stars, shooting star, distant peaks) ====
    RECT window_rc{
        stage.left + width / 2 - 14,
        stage.top + 12,
        std::min(stage.right - 14, stage.left + width / 2 + 32),
        stage.top + 56
    };
    // Bronze/gold casement
    fill_rect(window_rc.left - 3, window_rc.top - 3, window_rc.right + 3, window_rc.bottom + 3, RGB(164, 122, 62));
    fill_rect(window_rc.left - 2, window_rc.top - 2, window_rc.right + 2, window_rc.bottom + 2, RGB(94, 64, 40));
    // Night sky gradient (indigo → midnight)
    const int window_height = static_cast<int>(window_rc.bottom - window_rc.top);
    auto sky_color_at = [&](int y) {
        int depth = (y - window_rc.top) * 255 / std::max(1, window_height);
        int r = 14 + depth / 12;
        int g = 10 + depth / 8;
        int b = std::min(120, 48 + depth / 3);
        return RGB(r, g, b);
    };
    for (int y = window_rc.top; y < window_rc.bottom; y += 2) {
        fill_rect(window_rc.left, y, window_rc.right, std::min<int>(static_cast<int>(window_rc.bottom), y + 2), sky_color_at(y));
    }
    // Crescent moon (phase advances slowly)
    {
        int moon_cx = window_rc.left + 5;
        int moon_cy = window_rc.top + 8;
        int phase = static_cast<int>(sidebar_art_frame_ / 48ULL) % 4;
        for (int dy = -3; dy <= 3; ++dy) {
            for (int dx = -3; dx <= 3; ++dx) {
                if (dx * dx + dy * dy <= 9) {
                    fill_rect(moon_cx + dx, moon_cy + dy, moon_cx + dx + 1, moon_cy + dy + 1, RGB(248, 238, 180));
                }
            }
        }
        int carve = 1 + phase;
        for (int dy = -3; dy <= 3; ++dy) {
            for (int dx = -3; dx <= 3; ++dx) {
                int cdx = dx - carve;
                if (cdx * cdx + dy * dy <= 9) {
                    fill_rect(moon_cx + dx, moon_cy + dy, moon_cx + dx + 1, moon_cy + dy + 1, sky_color_at(moon_cy + dy));
                }
            }
        }
    }
    // Twinkling stars (fixed constellation, on/off per frame)
    {
        static const int star_dx[] = { 3, 12, 18, 24, 32, 38, 7, 22, 34, 15, 28, 5, 36 };
        static const int star_dy[] = { 4, 2, 12, 5, 9, 3, 20, 18, 22, 25, 14, 28, 26 };
        static const int star_period[] = { 3, 4, 5, 3, 4, 5, 6, 3, 4, 5, 6, 4, 3 };
        for (int i = 0; i < 13; ++i) {
            int sx = window_rc.left + star_dx[i];
            int sy = window_rc.top + star_dy[i];
            if (sx < window_rc.right - 1 && sy < window_rc.bottom - 12) {
                bool on = ((static_cast<int>(sidebar_art_frame_) + i * 3) % (6 + star_period[i])) < 4;
                if (on) {
                    fill_rect(sx, sy, sx + 1, sy + 1, RGB(252, 248, 224));
                    if ((i % 3) == 0) {
                        fill_rect(sx - 1, sy, sx, sy + 1, RGB(188, 180, 140));
                        fill_rect(sx + 1, sy, sx + 2, sy + 1, RGB(188, 180, 140));
                        fill_rect(sx, sy - 1, sx + 1, sy, RGB(188, 180, 140));
                        fill_rect(sx, sy + 1, sx + 1, sy + 2, RGB(188, 180, 140));
                    }
                }
            }
        }
    }
    // Shooting star trail (brief window in the 32-frame cycle)
    if (frame32 >= 10 && frame32 <= 14) {
        int step = frame32 - 10;
        int sx = window_rc.left + 6 + step * 4;
        int sy = window_rc.top + 4 + step * 2;
        if (sx + 3 < window_rc.right && sy + 1 < window_rc.bottom - 10) {
            fill_rect(sx, sy, sx + 1, sy + 1, RGB(255, 252, 220));
            fill_rect(std::max<int>(window_rc.left, sx - 2), sy, sx, sy + 1, RGB(200, 188, 120));
            fill_rect(std::max<int>(window_rc.left, sx - 4), sy - 1, std::max<int>(window_rc.left, sx - 2), sy, RGB(120, 112, 72));
        }
    }
    // Distant mountain silhouette at the horizon
    {
        int horizon = window_rc.bottom - 8;
        fill_rect(window_rc.left, horizon, window_rc.right, window_rc.bottom, RGB(22, 14, 36));
        fill_rect(window_rc.left + 2, horizon - 3, window_rc.left + 10, horizon, RGB(30, 20, 46));
        fill_rect(window_rc.left + 8, horizon - 5, window_rc.left + 20, horizon, RGB(26, 16, 40));
        fill_rect(window_rc.left + 18, horizon - 4, window_rc.left + 30, horizon, RGB(30, 20, 46));
        fill_rect(window_rc.left + 26, horizon - 6, window_rc.right - 2, horizon, RGB(22, 12, 34));
    }
    // Stained-glass leading (bronze cross mullions)
    {
        int mx = window_rc.left + (window_rc.right - window_rc.left) / 2;
        int my = window_rc.top + (window_rc.bottom - window_rc.top) / 2;
        fill_rect(mx - 1, window_rc.top, mx + 1, window_rc.bottom, RGB(132, 92, 48));
        fill_rect(window_rc.left, my - 1, window_rc.right, my + 1, RGB(132, 92, 48));
    }

    // Velvet curtains with gold tassels (gentle sway)
    int curtain_shift = (frame4 == 1) ? 1 : (frame4 == 3 ? -1 : 0);
    fill_rect(window_rc.left - 9 + curtain_shift, window_rc.top - 2, window_rc.left - 1 + curtain_shift, window_rc.bottom + 6, RGB(108, 40, 120));
    fill_rect(window_rc.left - 6 + curtain_shift, window_rc.top - 2, window_rc.left - 3 + curtain_shift, window_rc.bottom + 6, RGB(154, 82, 166));
    fill_rect(window_rc.right + 1 - curtain_shift, window_rc.top - 2, window_rc.right + 9 - curtain_shift, window_rc.bottom + 6, RGB(108, 40, 120));
    fill_rect(window_rc.right + 3 - curtain_shift, window_rc.top - 2, window_rc.right + 6 - curtain_shift, window_rc.bottom + 6, RGB(154, 82, 166));
    fill_rect(window_rc.left - 7 + curtain_shift, window_rc.bottom + 3, window_rc.left - 3 + curtain_shift, window_rc.bottom + 6, RGB(228, 176, 84));
    fill_rect(window_rc.right + 3 - curtain_shift, window_rc.bottom + 3, window_rc.right + 7 - curtain_shift, window_rc.bottom + 6, RGB(228, 176, 84));

    // ==== Astrolabe medallion above the window ====
    {
        int med_cx = window_rc.left + (window_rc.right - window_rc.left) / 2;
        int med_cy = stage.top + 5;
        bool glow = (frame12 < 6);
        COLORREF disc = glow ? RGB(204, 156, 74) : RGB(176, 132, 58);
        fill_rect(med_cx - 4, med_cy - 1, med_cx + 4, med_cy + 2, disc);
        fill_rect(med_cx - 3, med_cy - 2, med_cx + 3, med_cy + 3, disc);
        fill_rect(med_cx - 2, med_cy + 3, med_cx + 2, med_cy + 4, RGB(108, 78, 38));
        int rot = frame8 / 2;
        COLORREF star = glow ? RGB(255, 244, 182) : RGB(210, 192, 122);
        if ((rot & 1) == 0) {
            fill_rect(med_cx, med_cy - 1, med_cx + 1, med_cy + 2, star);
            fill_rect(med_cx - 2, med_cy, med_cx + 3, med_cy + 1, star);
        } else {
            fill_rect(med_cx - 1, med_cy - 1, med_cx + 2, med_cy + 2, star);
        }
    }

    // ==== Bookshelves on the back wall (when there's room beside the window) ====
    auto draw_bookshelf = [&](int left, int right, int top, int bot, int seed) {
        if (right <= left + 6 || bot <= top + 8) return;
        fill_rect(left - 1, top - 1, right + 1, bot + 1, RGB(54, 32, 20));
        fill_rect(left, top, right, bot, RGB(36, 22, 14));
        static const COLORREF spines[] = {
            RGB(162, 48, 48), RGB(80, 122, 178), RGB(58, 138, 86),
            RGB(196, 148, 62), RGB(130, 72, 158), RGB(216, 154, 88),
            RGB(92, 50, 170)
        };
        int shelves = 3;
        int shelf_h = (bot - top) / shelves;
        for (int row = 0; row < shelves; ++row) {
            int row_top = top + row * shelf_h + 1;
            int row_bot = top + (row + 1) * shelf_h - 1;
            fill_rect(left, row_bot, right, row_bot + 1, RGB(88, 58, 34));
            int bx = left + 1;
            int idx = seed + row;
            while (bx + 2 < right) {
                int bw = 2 + ((bx + row) & 1);
                fill_rect(bx, row_top, std::min(right - 1, bx + bw), row_bot, spines[idx % 7]);
                if ((idx % 3) == 0) {
                    fill_rect(bx, row_top, std::min(right - 1, bx + bw), row_top + 1, RGB(220, 176, 82));
                }
                bx += bw + 1;
                ++idx;
            }
        }
    };
    {
        int bs_top = arch_top + 14;
        int bs_bot = arch_top + 40;
        int left_bs_right = std::min(window_rc.left - 6, stage.left + 42);
        draw_bookshelf(stage.left + 20, left_bs_right, bs_top, bs_bot, 0);
        int right_bs_left = std::max(window_rc.right + 6, stage.right - 42);
        draw_bookshelf(right_bs_left, stage.right - 20, bs_top, bs_bot, 2);
    }

    // Zodiac banner tapestry with pulsing sigil
    fill_rect(stage.left + 18, stage.top + 24, stage.left + 31, stage.top + 48, RGB(62, 38, 84));
    fill_rect(stage.left + 19, stage.top + 25, stage.left + 30, stage.top + 47, RGB(88, 48, 104));
    fill_rect(stage.left + 20, stage.top + 26, stage.left + 29, stage.top + 46, RGB(178, 82, 164));
    {
        COLORREF sigil = (frame6 >= 3) ? RGB(255, 236, 140) : RGB(232, 192, 108);
        // crescent
        fill_rect(stage.left + 22, stage.top + 30, stage.left + 27, stage.top + 34, sigil);
        fill_rect(stage.left + 23, stage.top + 31, stage.left + 26, stage.top + 33, RGB(178, 82, 164));
        // four-point star
        fill_rect(stage.left + 24, stage.top + 36, stage.left + 25, stage.top + 42, sigil);
        fill_rect(stage.left + 22, stage.top + 38, stage.left + 27, stage.top + 39, sigil);
    }
    // Tapestry tassels
    fill_rect(stage.left + 19, stage.top + 47, stage.left + 21, stage.top + 50, RGB(208, 164, 72));
    fill_rect(stage.left + 28, stage.top + 47, stage.left + 30, stage.top + 50, RGB(208, 164, 72));

    // Crystal orb sconce (right wall) with a swirling inner glyph
    int orb_bright = (frame6 == 2 || frame6 == 3) ? 255 : 220;
    fill_rect(stage.right - 28, stage.top + 31, stage.right - 14, stage.top + 45, RGB(54, 34, 72));
    fill_rect(stage.right - 25, stage.top + 18, stage.right - 17, stage.top + 26, RGB(180, 130, 255));
    fill_rect(stage.right - 23, stage.top + 20, stage.right - 19, stage.top + 24, RGB(orb_bright, 232, 255));
    {
        int sc = frame6;
        int ox = stage.right - 21 + ((sc & 1) == 0 ? 0 : 1);
        int oy = stage.top + 21 + ((sc / 2) & 1);
        fill_rect(ox, oy, ox + 1, oy + 1, RGB(255, 196, 246));
    }
    fill_rect(stage.right - 21, stage.top + 26, stage.right - 20, stage.top + 30, RGB(228, 186, 120));
    if (frame6 >= 3) {
        fill_rect(stage.right - 26, stage.top + 17, stage.right - 16, stage.top + 18, RGB(120, 80, 180));
        fill_rect(stage.right - 26, stage.top + 26, stage.right - 16, stage.top + 27, RGB(120, 80, 180));
    }

    // ==== Fireplace on the left wall (animated flames, logs, hearth glow) ====
    {
        int fp_cx = stage.left + 14;
        int fp_top = floor_y - 36;
        int fp_bot = floor_y + 6;
        int fp_half = 10;
        // Stone mantel
        fill_rect(fp_cx - fp_half - 2, fp_top - 3, fp_cx + fp_half + 2, fp_top, RGB(118, 88, 74));
        fill_rect(fp_cx - fp_half - 2, fp_top, fp_cx + fp_half + 2, fp_top + 2, RGB(84, 62, 54));
        // Arched stone surround
        fill_rect(fp_cx - fp_half, fp_top + 2, fp_cx + fp_half, fp_bot, RGB(70, 52, 52));
        fill_rect(fp_cx - fp_half + 1, fp_top + 3, fp_cx + fp_half - 1, fp_bot - 1, RGB(42, 28, 28));
        // Interior (soot)
        fill_rect(fp_cx - fp_half + 2, fp_top + 5, fp_cx + fp_half - 2, fp_bot - 2, RGB(18, 8, 8));
        // Flame layers (animated)
        int flick = frame4;
        int flame_top = fp_top + 6 + (flick == 2 ? -1 : (flick == 0 ? 1 : 0));
        int flame_bot = fp_bot - 3;
        fill_rect(fp_cx - fp_half + 3, flame_top + 2, fp_cx + fp_half - 3, flame_bot, RGB(214, 78, 28));
        fill_rect(fp_cx - fp_half + 4, flame_top + 4 + (flick == 1 ? -1 : 0), fp_cx + fp_half - 4, flame_bot - 1, RGB(248, 162, 52));
        fill_rect(fp_cx - 3, flame_top + 3, fp_cx + 3, flame_bot - 2, RGB(252, 216, 110));
        fill_rect(fp_cx - 1, flame_top, fp_cx + 1, flame_top + 3, RGB(244, 118, 36));
        int flame_sway = (flick == 1) ? 1 : (flick == 3 ? -1 : 0);
        fill_rect(fp_cx - 2 + flame_sway, flame_top + 1, fp_cx + 2 + flame_sway, flame_top + 4, RGB(250, 182, 68));
        // Logs and embers
        fill_rect(fp_cx - fp_half + 3, flame_bot - 2, fp_cx + fp_half - 3, flame_bot, RGB(86, 48, 22));
        fill_rect(fp_cx - fp_half + 2, flame_bot - 1, fp_cx - fp_half + 6, flame_bot + 1, RGB(60, 32, 14));
        fill_rect(fp_cx + fp_half - 6, flame_bot - 1, fp_cx + fp_half - 2, flame_bot + 1, RGB(60, 32, 14));
        if (flick != 0) {
            fill_rect(fp_cx - fp_half + 3, flame_bot - 1, fp_cx - fp_half + 4, flame_bot, RGB(252, 162, 58));
            fill_rect(fp_cx + fp_half - 4, flame_bot - 1, fp_cx + fp_half - 3, flame_bot, RGB(252, 162, 58));
        }
        // Hearth stones
        fill_rect(fp_cx - fp_half - 3, fp_bot - 1, fp_cx + fp_half + 3, fp_bot + 3, RGB(102, 76, 62));
        fill_rect(fp_cx - fp_half - 3, fp_bot + 3, fp_cx + fp_half + 3, fp_bot + 5, RGB(74, 54, 44));
        // Warm light spilling onto the floor
        if (frame6 < 4) {
            fill_rect(fp_cx - fp_half - 4, fp_bot + 5, fp_cx + fp_half + 10, fp_bot + 8, RGB(120, 66, 38));
        }
    }

    // Wooden floor planks with ornate rug runner
    fill_rect(stage.left + 6, floor_y - 4, stage.right - 6, floor_y + 6, RGB(94, 66, 44));
    fill_rect(stage.left + 6, floor_y + 6, stage.right - 6, stage.bottom - 6, RGB(38, 26, 24));
    for (int x = stage.left + 10; x < stage.right - 8; x += 20) {
        fill_rect(x, floor_y + 7, x + 8, stage.bottom - 7, RGB(52, 38, 34));
    }
    for (int x = stage.left + 14; x < stage.right - 18; x += 22) {
        fill_rect(x, floor_y + 10, x + 6, floor_y + 16, RGB(88, 66, 58));
        fill_rect(x + 2, floor_y + 12, x + 4, floor_y + 14, RGB(124, 98, 84));
    }
    {
        int rug_l = stage.left + 30;
        int rug_r = stage.right - 30;
        int rug_t = floor_y + 5;
        int rug_b = floor_y + 11;
        if (rug_r > rug_l + 8) {
            fill_rect(rug_l, rug_t, rug_r, rug_b, RGB(128, 32, 40));
            fill_rect(rug_l, rug_t, rug_r, rug_t + 1, RGB(216, 168, 72));
            fill_rect(rug_l, rug_b - 1, rug_r, rug_b, RGB(216, 168, 72));
            for (int x = rug_l + 4; x + 4 < rug_r; x += 8) {
                fill_rect(x, rug_t + 2, x + 2, rug_t + 4, RGB(216, 168, 72));
                if (x + 6 < rug_r) {
                    fill_rect(x + 4, rug_t + 2, x + 6, rug_t + 4, RGB(176, 60, 64));
                }
            }
        }
    }

    // ==== Particles: dust motes, fireflies, fireplace embers ====
    for (int mote = 0; mote < 5; ++mote) {
        int stride = std::max(18, width - 28);
        int base_x = stage.left + 14 + ((mote * 27) % stride);
        int phase = (static_cast<int>(sidebar_art_frame_) + mote * 4) % 16;
        int mx = base_x + sine_table[phase] / 2;
        int vertical_range = std::max(8, height - 60);
        int my = stage.top + 24 + ((static_cast<int>(sidebar_art_frame_ / 2ULL) + mote * 11) % vertical_range);
        COLORREF color = ((mote & 1) == 0) ? RGB(255, 224, 120) : RGB(158, 232, 252);
        if (mx > stage.left + 6 && mx + 2 < stage.right - 6 && my + 2 < stage.bottom - 12) {
            fill_rect(mx, my, mx + 2, my + 2, color);
        }
    }
    // Fireflies (pulse + organic float above the floor)
    for (int ff = 0; ff < 3; ++ff) {
        int base_x = stage.left + width / 4 + ff * (width / 4);
        int phase_x = (static_cast<int>(sidebar_art_frame_) + ff * 5) % 16;
        int phase_y = (static_cast<int>(sidebar_art_frame_ / 2ULL) + ff * 7) % 16;
        int fx = base_x + sine_table[phase_x];
        int fy = stage.top + 40 + sine_table[phase_y] * 2 + ff * 6;
        bool bright = (((static_cast<int>(sidebar_art_frame_ / 3ULL)) + ff) & 3) < 2;
        COLORREF body = bright ? RGB(248, 252, 182) : RGB(160, 176, 96);
        COLORREF glow = bright ? RGB(212, 220, 128) : RGB(80, 92, 46);
        if (fx > stage.left + 10 && fx + 2 < stage.right - 10 && fy > stage.top + 14 && fy + 2 < floor_y - 8) {
            fill_rect(fx, fy, fx + 2, fy + 2, body);
            fill_rect(fx - 1, fy, fx, fy + 2, glow);
            fill_rect(fx + 2, fy, fx + 3, fy + 2, glow);
            fill_rect(fx, fy - 1, fx + 2, fy, glow);
            fill_rect(fx, fy + 2, fx + 2, fy + 3, glow);
        }
    }
    // Embers drifting up from the hearth
    for (int eb = 0; eb < 3; ++eb) {
        int base_x = stage.left + 14;
        int phase = (static_cast<int>(sidebar_art_frame_ * 2ULL) + eb * 9) % 24;
        int ex = base_x + (eb - 1) * 3 + sine_table[phase % 16] / 2;
        int ey = floor_y - 6 - phase;
        if (ey > stage.top + 6 && ex > stage.left + 4 && ex + 1 < stage.right) {
            int brightness = std::max(60, 255 - phase * 4);
            int glow_g = std::min(180, brightness / 2 + 30);
            fill_rect(ex, ey, ex + 1, ey + 1, RGB(std::min(255, brightness), glow_g, 20));
        }
    }

    RECT erasmus_box{ stage.left + 8, stage.top + 18, stage.left + width / 2 + 12, stage.bottom - 12 };
    RECT fenrus_box{ std::max(stage.left + width / 2 - 18, erasmus_box.right - 12), stage.top + 18, stage.right - 8, stage.bottom - 12 };

    auto draw_erasmus = [&](const RECT& box) {
        int cell = 3;
        int cx = box.left + 56;
        int bob = (frame3 == 1) ? 1 : (frame3 == 2 ? -1 : 0);
        int base_y = floor_y - 2 + bob;
        auto put = [&](int px, int py, COLORREF color) {
            int sx = cx + px * cell;
            int sy = base_y - (py + 1) * cell;
            fill_rect(sx, sy, sx + cell, sy + cell, color);
        };
        auto put_r = [&](int px1, int px2, int py, COLORREF color) {
            for (int px = px1; px <= px2; ++px) {
                put(px, py, color);
            }
        };

        const bool review_pose = (erasmus_status == "awaiting_review");
        const bool casting_pose = (erasmus_status == "planning" || erasmus_status == "reviewing");
        const bool tea_pose = !review_pose && !casting_pose;
        const int beard_shift = (frame4 == 1) ? 1 : 0;

        COLORREF bk = RGB(8, 8, 12);
        COLORREF throne_dark = RGB(94, 42, 28);
        COLORREF throne = RGB(136, 74, 42);
        COLORREF throne_light = RGB(184, 120, 70);
        COLORREF robe_dark = RGB(54, 22, 86);
        COLORREF robe = RGB(112, 62, 152);
        COLORREF robe_light = RGB(198, 144, 226);
        COLORREF hat_dark = RGB(46, 20, 74);
        COLORREF hat = RGB(102, 56, 138);
        COLORREF hat_light = RGB(182, 132, 214);
        COLORREF band = RGB(248, 212, 98);
        COLORREF gem = (frame6 >= 3) ? RGB(255, 246, 184) : RGB(255, 192, 118);
        COLORREF skin = RGB(248, 214, 176);
        COLORREF eyebrow = RGB(224, 228, 238);
        COLORREF beard_dark = RGB(156, 170, 194);
        COLORREF beard = RGB(228, 236, 248);
        COLORREF beard_light = RGB(252, 252, 255);
        COLORREF tea = RGB(255, 224, 110);
        COLORREF steam = RGB(214, 244, 255);
        COLORREF note = RGB(180, 236, 255);
        COLORREF spark = RGB(255, 118, 228);
        COLORREF tome = RGB(98, 54, 24);
        COLORREF page = RGB(242, 232, 198);

        put_r(-10, 10, 0, throne_dark);
        put_r(-9, 9, 1, throne);
        put_r(-8, 8, 2, throne_light);
        for (int py = 3; py <= 10; ++py) {
            put_r(-11, -9, py, throne_dark);
            put_r(9, 11, py, throne_dark);
        }
        put_r(-8, -6, 9, throne);
        put_r(6, 8, 9, throne);
        put_r(-7, 7, 10, throne_light);
        put_r(-5, 5, 11, throne_light);

        put_r(1, 3, 23, bk);
        put(2, 24, bk);
        put(1, 23, hat_dark); put(2, 23, hat); put(3, 23, hat_dark);
        put_r(0, 4, 22, bk); put(1, 22, hat_dark); put(2, 22, hat); put(3, 22, hat_dark);
        put_r(-1, 5, 21, bk); put_r(0, 4, 21, hat_dark); put(2, 21, hat_light);
        put_r(-2, 6, 20, bk); put_r(-1, 5, 20, hat); put(2, 20, hat_light);
        put_r(-3, 7, 19, bk); put_r(-2, 6, 19, hat); put(1, 19, hat_light); put(2, 19, hat_light);
        put_r(-4, 8, 18, bk); put_r(-3, 7, 18, hat); put(1, 18, hat_light); put(2, 18, hat_light);
        put_r(-5, 9, 17, bk); put(-5, 17, hat_dark); put_r(-4, 8, 17, hat); put_r(1, 2, 17, hat_light); put(9, 17, hat_dark);
        put_r(-6, 8, 16, bk); put(-6, 16, hat_dark); put_r(-5, 7, 16, hat); put_r(0, 2, 16, hat_light); put(8, 16, hat_dark);
        put_r(-7, 8, 15, bk); put_r(-5, 6, 15, band);
        put_r(-6, 7, 14, bk); put_r(-1, 0, 14, band); put(1, 14, gem);
        put_r(-6, 7, 13, bk); put(-5, 13, beard_dark); put(-4, 13, beard); put(4, 13, beard); put(5, 13, beard_dark);

        put_r(-4, 5, 12, bk); put_r(-3, 4, 12, skin);
        put(0, 12, eyebrow); put(1, 12, bk); put(3, 12, eyebrow); put(4, 12, bk);
        put_r(-4, 5, 11, bk); put_r(-3, 4, 11, skin); put(2, 11, bk); put(5, 11, skin);
        put_r(-5, 6, 10, bk); put(-4, 10, beard_dark); put(-3, 10, beard); put(-2, 10, beard);
        put(-1, 10, beard_light); put(0, 10, beard_light); put(1, 10, skin); put(2, 10, skin);
        put(3, 10, beard_light); put(4, 10, beard); put(5, 10, beard_dark); put(6, 10, skin);
        put_r(-5, 6, 9, bk); put(-4, 9, beard_dark); put(-3, 9, beard); put(-2, 9, beard);
        put_r(-1, 2, 9, beard_light); put(3, 9, beard); put(4, 9, beard); put(5, 9, beard_dark);
        put_r(-5, 5, 8, bk); put(-4, 8, beard_dark); put_r(-3, 2, 8, beard); put(-1, 8, beard_light);
        put(0, 8 + beard_shift, beard_light); put(1, 8 + beard_shift, beard_light); put(3, 8, beard_dark);
        put_r(-4, 4, 7, bk); put(-3, 7, beard_dark); put_r(-2, 1, 7, beard); put(0, 7 + beard_shift, beard_light); put(2, 7, beard_dark);
        put_r(-3, 3, 6, bk); put(-1, 6, beard); put(0, 6 + beard_shift, beard_light); put(1, 6, beard_dark);
        put_r(-5, 5, 5, robe_dark); put_r(-4, 4, 5, robe); put_r(0, 1, 5, robe_light);
        put_r(-6, 5, 4, robe_dark); put_r(-5, 4, 4, robe); put_r(0, 1, 4, robe_light);
        put_r(-7, 6, 3, robe_dark); put_r(-6, 5, 3, robe); put_r(0, 1, 3, robe_light);
        put_r(-7, 6, 2, robe_dark); put_r(-6, 5, 2, robe); put_r(0, 1, 2, robe_light);
        put_r(-8, 7, 1, bk); put_r(-7, 6, 1, robe_dark);
        put(-3, 0, bk); put(-2, 0, bk); put(3, 0, bk); put(4, 0, bk);

        put(-8, 6, skin); put(-7, 6, skin);
        put(7, 6, skin); put(8, 6, skin);
        put_r(-4, 1, 2, RGB(126, 76, 166));
        put_r(-4, 1, 1, RGB(98, 56, 132));

        if (tea_pose) {
            put(9, 6, tea); put(10, 6, tea); put(11, 6, RGB(244, 240, 228));
            put(10, 7, tea); put(11, 7, RGB(255, 248, 196));
            put(10, 9, steam); put(11, 10, steam); put(9, 10 + (frame4 == 2 ? 1 : 0), steam);
        } else if (review_pose) {
            put(9, 9, note); put(10, 10, note); put(11, 11, note);
            put(12, 12, note); put(10, 8, note); put(12, 10, steam);
            put(9, 6, tome); put(10, 6, tome); put(11, 6, tome);
            put(9, 5, page); put(10, 5, page); put(11, 5, RGB(208, 184, 92));
        } else {
            put(9, 6, spark); put(10, 7, RGB(255, 244, 120));
            put(11, 8, spark); put(12, 7, RGB(255, 244, 120));
            put(11, 6, spark); put(10, 5, spark);
            put(9, 10, RGB(192, 146, 255)); put(10, 11, RGB(255, 250, 180)); put(11, 10, RGB(192, 146, 255));
        }
    };

    auto draw_fenrus = [&](const RECT& box) {
        int cell = 2;
        int cx = box.left + 34;
        int bob = (frame4 == 1) ? 1 : (frame4 == 3 ? -1 : 0);
        int base_y = floor_y - 2 + bob;
        auto put = [&](int px, int py, COLORREF color) {
            int sx = cx + px * cell;
            int sy = base_y - (py + 1) * cell;
            fill_rect(sx, sy, sx + cell, sy + cell, color);
        };
        auto put_r = [&](int px1, int px2, int py, COLORREF color) {
            for (int px = px1; px <= px2; ++px) {
                put(px, py, color);
            }
        };

        bool holding_book = (fenrus_status == "reviewing" || fenrus_status == "planning");
        bool holding_cheese = (!holding_book && fenrus_status == "supervising");
        bool casting = !holding_book && !holding_cheese;
        int tail_y = (frame4 == 0) ? 4 : (frame4 == 1 ? 5 : (frame4 == 2 ? 6 : 5));
        int paw_y = casting ? (13 + (frame3 == 1 ? 1 : 0)) : 9;

        COLORREF bk = RGB(0, 0, 0);
        COLORREF db = RGB(20, 28, 78);
        COLORREF bl = RGB(48, 66, 144);
        COLORREF lb = RGB(96, 122, 210);
        COLORREF ys = RGB(255, 246, 96);
        COLORREF gr = RGB(138, 126, 118);
        COLORREF gl = RGB(184, 172, 164);
        COLORREF gw = RGB(214, 204, 194);
        COLORREF gd = RGB(90, 80, 72);
        COLORREF pk = RGB(228, 152, 150);
        COLORREF pd = RGB(188, 120, 118);
        COLORREF ey = RGB(12, 12, 12);
        COLORREF es = RGB(255, 255, 255);
        COLORREF wh = RGB(170, 158, 150);
        COLORREF tl = RGB(178, 160, 150);
        COLORREF gb = RGB(208, 176, 58);
        COLORREF page = RGB(240, 232, 200);
        COLORREF book = RGB(88, 48, 18);
        COLORREF book_clasp = RGB(216, 182, 78);
        COLORREF cheese_dark = RGB(190, 148, 18);
        COLORREF cheese = RGB(252, 208, 42);
        COLORREF cheese_light = RGB(255, 234, 96);
        COLORREF cheese_hole = RGB(214, 166, 18);
        COLORREF magic = RGB(168, 102, 224);

        put(0, 25, bk);
        put(-1, 24, bk); put(0, 24, db); put(1, 24, bk);
        put_r(-2, 2, 23, bk); put(-1, 23, bl); put(0, 23, ys); put(1, 23, bl);
        put_r(-3, 3, 22, bk); put_r(-2, 2, 22, bl); put(0, 22, lb);
        put_r(-4, 4, 21, bk); put_r(-3, 3, 21, bl); put(0, 21, lb);
        put_r(-4, 4, 20, bk); put(-4, 20, db); put_r(-3, 3, 20, bl); put(0, 20, lb); put(-1, 20, lb);
        put_r(-4, 4, 19, bk); put(-4, 19, db); put_r(-3, 3, 19, bl); put(0, 19, lb); put(-1, 19, lb);
        put_r(-5, 5, 18, bk); put(-5, 18, db); put_r(-4, 4, 18, bl); put(0, 18, lb); put(-1, 18, lb); put(5, 18, db);
        put(-6, 18, bk); put(6, 18, bk);
        put_r(-6, 6, 17, bk); put(-6, 17, db); put_r(-5, 5, 17, bl); put(6, 17, db);
        put(-7, 17, bk); put(-6, 17, pk); put(-5, 17, pd);
        put(5, 17, pd); put(6, 17, pk); put(7, 17, bk);

        put_r(-5, 5, 16, bk); put_r(-4, 4, 16, gr); put_r(-2, 2, 16, gl);
        put_r(-5, 5, 15, bk); put(-4, 15, gr);
        put(-3, 15, gl); put(-2, 15, gl); put(-1, 15, ey); put(0, 15, es);
        put(1, 15, gl); put(2, 15, gl); put(3, 15, ey); put(4, 15, es);
        put(-6, 14, wh); put_r(-5, 5, 14, bk); put(-4, 14, gr); put(-3, 14, gl);
        put(-2, 14, gr); put_r(-1, 1, 14, gl); put_r(0, 1, 14, gw);
        put(2, 14, gr); put(3, 14, gl); put(4, 14, gr); put(6, 14, wh);
        put(-7, 13, wh); put(-6, 13, wh);
        put_r(-5, 5, 13, bk); put(-4, 13, gr); put(-3, 13, gl);
        put_r(-2, 2, 13, gw); put(0, 13, pk); put(1, 13, pk);
        put(3, 13, gw); put(4, 13, gr); put(6, 13, wh); put(7, 13, wh);
        put_r(-5, 5, 12, bk); put(-4, 12, bk);
        put(-3, 12, gr); put(-2, 12, gr); put_r(-1, 1, 12, gw);
        put(0, 12, gd); put(1, 12, gd); put(2, 12, gw); put(3, 12, gr);
        put(4, 12, bk); put(5, 12, bk);

        put_r(-5, 5, 11, bk); put(-5, 11, db); put_r(-4, 4, 11, bl); put(0, 11, lb); put(-1, 11, lb); put(5, 11, db);
        put_r(-6, 6, 10, bk); put(-6, 10, db); put_r(-5, 5, 10, bl); put(0, 10, lb); put(-1, 10, lb); put(6, 10, db);
        put_r(-6, 6, 9, bk); put(-6, 9, db); put_r(-5, 5, 9, bl); put(0, 9, lb); put(-1, 9, lb); put(6, 9, db);
        put_r(-6, 6, 8, bk); put(-6, 8, db); put_r(-5, 5, 8, gb); put(0, 8, ys); put(-1, 8, ys); put(6, 8, db);
        put_r(-7, 7, 7, bk); put(-7, 7, db); put_r(-6, 6, 7, bl); put(0, 7, lb); put(-1, 7, lb); put(7, 7, db);
        put_r(-7, 7, 6, bk); put(-7, 6, db); put_r(-6, 6, 6, bl); put(0, 6, lb); put(-1, 6, lb); put(7, 6, db);
        put_r(-8, 8, 5, bk); put(-8, 5, db); put_r(-7, 7, 5, bl); put(0, 5, lb); put(-1, 5, lb); put(8, 5, db);
        put_r(-8, 8, 4, bk); put(-8, 4, db); put_r(-7, 7, 4, bl); put(0, 4, lb); put(-1, 4, lb); put(8, 4, db);
        put_r(-8, 8, 3, bk); put(-8, 3, db); put_r(-7, 7, 3, bl); put(0, 3, lb); put(-1, 3, lb); put(8, 3, db);
        put_r(-8, 8, 2, bk); put_r(-7, 7, 2, db);
        put_r(-4, -3, 1, bk); put(-3, 1, gr); put(-4, 1, gr);
        put_r(3, 4, 1, bk); put(3, 1, gr); put(4, 1, gr);
        put_r(-4, -3, 0, bk); put_r(3, 4, 0, bk);

        put(-8, 10, bk); put(-7, 10, bl); put(-6, 10, bk);
        put(-9, 9, bk); put(-8, 9, bl); put(-7, 9, db);
        put(-9, 8, bk); put(-8, 8, bl); put(-7, 8, db);
        put(-9, 7, bk); put(-8, 7, gl); put(-7, 7, gr);

        if (casting) {
            put(6, 10, bk); put(7, 10, bl); put(8, 10, bk);
            put(7, 11, bk); put(8, 11, bl); put(9, 11, bk);
            put(7, 12, bk); put(8, 12, bl); put(9, 12, bk);
            put(7, paw_y, bk); put(8, paw_y, gl); put(9, paw_y, gr);
        } else {
            put(6, 10, bk); put(7, 10, bl); put(8, 10, bk);
            put(7, 9, db); put(8, 9, bl); put(9, 9, bk);
            put(7, 8, db); put(8, 8, bl); put(9, 8, bk);
            put(7, 7, gr); put(8, 7, gl); put(9, 7, bk);
        }

        if (holding_book) {
            put(10, 10, book); put(11, 10, book); put(12, 10, book);
            put(10, 9, page); put(11, 9, page); put(12, 9, book_clasp);
            put(10, 8, page); put(11, 8, page); put(12, 8, book);
            put(9, 9, book); put(9, 8, book);
        } else if (holding_cheese) {
            put(10, 8, cheese_light); put(11, 8, cheese); put(12, 8, cheese_light);
            put(10, 7, cheese_dark); put(11, 7, cheese_hole); put(12, 7, cheese);
            put(11, 6, cheese_dark);
        } else {
            put(10, 13, magic); put(11, 14, ys); put(12, 13, magic);
            put(11, 12, ys); put(10, 12, magic); put(12, 12, magic);
        }

        put(-9, tail_y, bk); put(-8, tail_y, tl);
        put(-10, tail_y + 1, bk); put(-9, tail_y + 1, tl);
        put(-11, tail_y + 2, bk); put(-10, tail_y + 2, tl);
        put(-11, tail_y + 3, tl); put(-10, tail_y + 3, bk);
        put(-11, tail_y + 4, bk); put(-10, tail_y + 4, tl);
    };

    draw_erasmus(erasmus_box);
    draw_fenrus(fenrus_box);

    auto draw_bubble = [&](const RECT& anchor, bool left_side, COLORREF accent, const std::wstring& text) {
        RECT bubble{};
        if (left_side) {
            bubble.left = std::max(stage.left + 10, anchor.left + 4);
            bubble.right = std::min(stage.right - 18, bubble.left + 116);
        } else {
            bubble.right = std::min(stage.right - 10, anchor.right - 2);
            bubble.left = std::max(stage.left + 18, bubble.right - 120);
        }
        bubble.top = stage.top + 10;
        int bubble_width = static_cast<int>(bubble.right - bubble.left);
        RECT measure{ 0, 0, std::max(24, bubble_width - 12), 0 };
        DrawTextW(mem, text.c_str(), -1, &measure, DT_CENTER | DT_WORDBREAK | DT_CALCRECT | DT_NOPREFIX);
        int text_h = std::max(16, static_cast<int>(measure.bottom - measure.top));
        int bubble_h = std::clamp(text_h + 12, 28, 54);
        bubble.bottom = bubble.top + bubble_h;
        fill_rect(bubble.left, bubble.top, bubble.right, bubble.bottom, RGB(18, 18, 24));
        fill_rect(bubble.left, bubble.top, bubble.right, bubble.top + 2, accent);
        fill_rect(bubble.left, bubble.bottom - 2, bubble.right, bubble.bottom, RGB(42, 42, 56));
        fill_rect(bubble.left, bubble.top, bubble.left + 2, bubble.bottom, RGB(42, 42, 56));
        fill_rect(bubble.right - 2, bubble.top, bubble.right, bubble.bottom, RGB(42, 42, 56));
        if (left_side) {
            fill_rect(bubble.left + 16, bubble.bottom, bubble.left + 24, bubble.bottom + 6, accent);
        } else {
            fill_rect(bubble.right - 24, bubble.bottom, bubble.right - 16, bubble.bottom + 6, accent);
        }
        SetBkMode(mem, TRANSPARENT);
        SetTextColor(mem, RGB(240, 240, 240));
        RECT text_rc{ bubble.left + 6, bubble.top + 6, bubble.right - 6, bubble.bottom - 4 };
        DrawTextW(mem, text.c_str(), -1, &text_rc, DT_CENTER | DT_VCENTER | DT_WORDBREAK | DT_NOPREFIX);
    };

    unsigned long long bubble_cycle = (sidebar_art_frame_ / 16ULL) % 20ULL;
    if (bubble_cycle == 2ULL) {
        static const std::array<std::wstring, 3> jokes{
            L"Tea first, then transmute.",
            L"Riddle: what compiles thrice?",
            L"Bubbles expose weak logic."
        };
        draw_bubble(erasmus_box, true, kErasmusColor, jokes[(sidebar_art_frame_ / 24ULL) % jokes.size()]);
    } else if (bubble_cycle == 11ULL) {
        static const std::array<std::wstring, 3> jokes{
            L"Cheese counts as research.",
            L"Verify twice, whiskers once.",
            L"Riddle me the flaky test."
        };
        draw_bubble(fenrus_box, false, kFenrusColor, jokes[(sidebar_art_frame_ / 24ULL) % jokes.size()]);
    }

    BitBlt(hdc, rc.left, rc.top, width, height, mem, 0, 0, SRCCOPY);
    SelectObject(mem, old_bitmap);
    DeleteObject(bitmap);
    DeleteDC(mem);
}
