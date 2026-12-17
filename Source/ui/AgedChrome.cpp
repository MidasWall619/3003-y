#include "AgedChrome.h"
#include <cmath>
#include <thread>
#include <vector>

namespace y3003::ui
{
using namespace juce;

//==============================================================================
// Noise
namespace
{
    inline uint32 hash3 (int x, int y, uint32 seed)
    {
        uint32 h = (uint32) x * 0x8da6b343u ^ (uint32) y * 0xd8163841u ^ seed * 0xcb1ab31fu;
        h ^= h >> 13; h *= 0x5bd1e995u; h ^= h >> 15;
        return h;
    }
    inline float hashf (int x, int y, uint32 seed) { return (float) (hash3 (x, y, seed) & 0xffffff) / 16777215.0f; }

    inline float smooth (float t) { return t * t * (3.0f - 2.0f * t); }

    float valueNoise (float x, float y, uint32 seed)
    {
        const int xi = (int) std::floor (x), yi = (int) std::floor (y);
        const float fx = smooth (x - (float) xi), fy = smooth (y - (float) yi);
        const float a = hashf (xi, yi, seed),     b = hashf (xi + 1, yi, seed);
        const float c = hashf (xi, yi + 1, seed), d = hashf (xi + 1, yi + 1, seed);
        return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy;
    }

    float fbm (float x, float y, uint32 seed, int octaves)
    {
        float sum = 0, amp = 0.5f, norm = 0;
        for (int i = 0; i < octaves; ++i)
        {
            sum += amp * valueNoise (x, y, seed + (uint32) i * 1013u);
            norm += amp; amp *= 0.5f; x *= 2.03f; y *= 2.03f;
        }
        return sum / norm;
    }

    inline float sstep (float a, float b, float x) { const float t = jlimit (0.0f, 1.0f, (x - a) / (b - a)); return smooth (t); }

    struct RGBA { float r = 0, g = 0, b = 0, a = 0; };

    // "over" composite in straight alpha
    inline void over (RGBA& dst, float r, float g, float b, float a)
    {
        if (a <= 0.0f) return;
        const float outA = a + dst.a * (1.0f - a);
        if (outA <= 0.0f) return;
        dst.r = (r * a + dst.r * dst.a * (1.0f - a)) / outA;
        dst.g = (g * a + dst.g * dst.a * (1.0f - a)) / outA;
        dst.b = (b * a + dst.b * dst.a * (1.0f - a)) / outA;
        dst.a = outA;
    }

    float edgeness (const Image::BitmapData& bd, int x, int y, int reach)
    {
        // How close are we to the outside of the mask (or the image border)?
        int out = 0, total = 0;
        for (int r = reach / 3; r <= reach; r += jmax (1, reach / 3))
        {
            const int pts[8][2] = { { x - r, y }, { x + r, y }, { x, y - r }, { x, y + r },
                                    { x - r, y - r }, { x + r, y + r }, { x + r, y - r }, { x - r, y + r } };
            for (auto& p : pts)
            {
                ++total;
                if (p[0] < 0 || p[1] < 0 || p[0] >= bd.width || p[1] >= bd.height
                    || bd.getPixelColour (p[0], p[1]).getAlpha() < 8)
                    ++out;
            }
        }
        return (float) out / (float) total;
    }

    // The heart of it: what fifty years did to this spot of chrome.
    RGBA wearAt (float px, float py, float edge, uint32 seed, const Wear& w)
    {
        const float x = px / w.scale, y = py / w.scale;
        RGBA o;

        // Tarnish film: brown/yellow haze, blotchy
        const float t = fbm (x / 150.0f, y / 150.0f, seed + 11, 4);
        over (o, 0.40f, 0.31f, 0.18f, sstep (0.42f, 0.80f, t) * 0.55f * w.tarnish);
        // Heat tint / oxide interference: faint blue-violet patches
        const float ht = fbm (x / 230.0f + 7.0f, y / 230.0f, seed + 23, 3);
        over (o, 0.30f, 0.27f, 0.50f, sstep (0.60f, 0.82f, ht) * 0.28f * w.tarnish);
        // Edge grime
        over (o, 0.11f, 0.09f, 0.06f, edge * edge * 0.65f * w.tarnish);

        // Rust: blooms that favour edges, stains around them, drips below
        const float thr = 0.80f - 0.09f * w.rust;
        const float rf = fbm (x / 46.0f, y / 46.0f, seed + 37, 5) + edge * 0.22f;
        float drip = 0.0f;
        {
            const float colStreak = valueNoise (x / 2.6f, 3.0f, seed + 41);
            for (int k = 1; k <= 4; ++k)
            {
                const float above = fbm (x / 46.0f, (y - (float) k * 11.0f) / 46.0f, seed + 37, 3) + edge * 0.22f;
                drip = jmax (drip, sstep (thr - 0.02f, thr + 0.05f, above) * (1.0f - (float) k / 5.0f));
            }
            drip *= sstep (0.35f, 0.85f, colStreak);
        }
        over (o, 0.48f, 0.25f, 0.10f, drip * 0.38f * w.rust);
        over (o, 0.44f, 0.22f, 0.09f, sstep (thr - 0.08f, thr, rf) * 0.42f * w.rust);
        if (rf > thr)
        {
            const float core = sstep (thr, thr + 0.05f, rf);
            const float grain = valueNoise (x / 1.9f, y / 1.9f, seed + 53) * 0.6f + valueNoise (x / 5.0f, y / 5.0f, seed + 59) * 0.4f;
            const float m = jlimit (0.0f, 1.0f, grain * 0.9f + (rf - thr) * 2.5f - 0.15f);
            // deep scale to bright orange flake, with bumpy shading
            const float shade = 0.75f + 0.5f * (valueNoise (x / 1.3f, y / 1.3f, seed + 61) - 0.5f);
            over (o, (0.20f + 0.50f * m) * shade, (0.08f + 0.22f * m) * shade, (0.04f + 0.06f * m) * shade, core * 0.96f * jmin (1.0f, w.rust));
        }

        // Pitting: tiny craters with a catch-light on the lower rim
        {
            const float cell = 7.0f;
            const int cx = (int) std::floor (x / cell), cy = (int) std::floor (y / cell);
            for (int oy = -1; oy <= 1; ++oy)
                for (int ox = -1; ox <= 1; ++ox)
                {
                    const int ix = cx + ox, iy = cy + oy;
                    const float h = hashf (ix, iy, seed + 71);
                    const float density = 0.07f * w.pits * (1.0f + 2.0f * sstep (thr - 0.15f, thr, rf));
                    if (h > density) continue;
                    const bool rusty = hashf (ix, iy, seed + 89) < 0.4f;
                    const float pxc = ((float) ix + hashf (ix, iy, seed + 73)) * cell;
                    const float pyc = ((float) iy + hashf (ix, iy, seed + 79)) * cell;
                    const float rad = 0.4f + 1.2f * hashf (ix, iy, seed + 83);
                    const float dx = x - pxc, dy = y - pyc, d = std::sqrt (dx * dx + dy * dy);
                    if (rusty && d < rad * 2.6f)   // pinpoint rust bleeding out of the pit
                        over (o, 0.50f, 0.26f, 0.10f, 0.35f * (1.0f - d / (rad * 2.6f)));
                    if (d < rad)
                        over (o, rusty ? 0.30f : 0.09f, rusty ? 0.13f : 0.07f, 0.05f, 0.75f * (1.0f - 0.4f * d / rad));
                    else if (d < rad + 0.9f && dy > 0.0f)
                        over (o, 1.0f, 0.98f, 0.94f, 0.35f * (1.0f - (d - rad) / 0.9f));
                }
        }
        return o;
    }
}

//==============================================================================
namespace
{
    template <typename Fn>
    void parallelRows (int height, Fn&& fn)
    {
        const int n = jlimit (1, 16, (int) std::thread::hardware_concurrency());
        std::vector<std::thread> pool;
        for (int t = 0; t < n; ++t)
            pool.emplace_back ([&, t] { for (int y = t; y < height; y += n) fn (y); });
        for (auto& th : pool) th.join();
    }
}

void ageInPlace (Image& img, uint32 seed, Wear w)
{
    {
        Image::BitmapData bd (img, Image::BitmapData::readWrite);
        const int reach = jmax (1, (int) (w.edgeReach * w.scale));
        parallelRows (bd.height, [&] (int y)
        {
            for (int x = 0; x < bd.width; ++x)
            {
                const auto c = bd.getPixelColour (x, y);
                if (c.getAlpha() == 0) continue;
                float edge;
                if (w.solid)
                {
                    const int d = jmin (jmin (x, bd.width - 1 - x), jmin (y, bd.height - 1 - y));
                    edge = 1.0f - sstep (0.0f, (float) reach * 2.0f, (float) d);
                }
                else
                    edge = edgeness (bd, x, y, reach);
                const auto o = wearAt ((float) x, (float) y, edge, seed, w);
                if (o.a <= 0.001f) continue;
                const float r = c.getFloatRed() * (1 - o.a) + o.r * o.a;
                const float g = c.getFloatGreen() * (1 - o.a) + o.g * o.a;
                const float b = c.getFloatBlue() * (1 - o.a) + o.b * o.a;
                bd.setPixelColour (x, y, Colour::fromFloatRGBA (r, g, b, c.getFloatAlpha()));
            }
        });
    }

    if (w.scratch > 0.0f)
    {
        Graphics g (img);
        Random rng ((int64) seed * 7919);
        const int n = (int) (w.scratch * (float) (img.getWidth() * img.getHeight()) / (900.0f * w.scale * w.scale));
        for (int i = 0; i < n; ++i)
        {
            const float x = rng.nextFloat() * (float) img.getWidth(), y = rng.nextFloat() * (float) img.getHeight();
            const float ang = (rng.nextFloat() < 0.6f ? rng.nextFloat() * 0.5f - 0.25f : rng.nextFloat() * 3.14f);
            const float len = (6.0f + rng.nextFloat() * 70.0f) * w.scale;
            Path p;
            p.startNewSubPath (x, y);
            p.quadraticTo (x + std::cos (ang) * len * 0.5f, y + std::sin (ang) * len * 0.5f + rng.nextFloat() * 3.0f,
                           x + std::cos (ang) * len, y + std::sin (ang) * len);
            g.setColour (Colours::white.withAlpha (0.05f + 0.12f * rng.nextFloat()));
            g.strokePath (p, PathStrokeType (0.6f * w.scale));
            g.setColour (Colours::black.withAlpha (0.05f + 0.08f * rng.nextFloat()));
            g.strokePath (p, PathStrokeType (0.5f * w.scale), AffineTransform::translation (0.0f, 0.7f * w.scale));
        }
    }
}

Image wearOverlay (const Image& mask, uint32 seed, Wear w)
{
    Image out (Image::ARGB, mask.getWidth(), mask.getHeight(), true);
    Image::BitmapData src (mask, Image::BitmapData::readOnly);
    Image::BitmapData dst (out, Image::BitmapData::writeOnly);
    const int reach = (int) (8.0f * w.scale);
    parallelRows (src.height, [&] (int y)
    {
        for (int x = 0; x < src.width; ++x)
        {
            const float m = src.getPixelColour (x, y).getFloatAlpha();
            if (m <= 0.0f) continue;
            const auto o = wearAt ((float) x, (float) y, edgeness (src, x, y, reach), seed, w);
            dst.setPixelColour (x, y, Colour::fromFloatRGBA (o.r, o.g, o.b, o.a * m));
        }
    });
    return out;
}

//==============================================================================
void paintBrushedChrome (Image& img, Rectangle<int> area, uint32 seed, float brightness)
{
    Image::BitmapData bd (img, Image::BitmapData::readWrite);
    const float h = (float) area.getHeight();
    for (int y = area.getY(); y < area.getBottom(); ++y)
    {
        const float yn = (float) (y - area.getY()) / h;
        // soft environment reflection, brighter toward the top like a window
        const float env = 0.10f * std::cos (yn * 3.3f) + 0.10f * std::exp (-std::pow ((yn - 0.10f) * 8.0f, 2.0f))
                        - 0.07f * std::exp (-std::pow ((yn - 0.55f) * 6.0f, 2.0f));
        for (int x = area.getX(); x < area.getRight(); ++x)
        {
            const float streak = valueNoise ((float) x / 380.0f, (float) y * 0.85f, seed) * 0.55f
                               + valueNoise ((float) x / 55.0f,  (float) y * 0.85f, seed + 5) * 0.30f
                               + hashf (x, y, seed + 9) * 0.15f;
            const float lum = jlimit (0.0f, 1.0f, (0.64f + env + (streak - 0.5f) * 0.16f) * brightness);
            bd.setPixelColour (x, y, Colour::fromFloatRGBA (lum * 0.97f, lum * 0.985f, lum * 1.01f, 1.0f));
        }
    }
}

void paintPinstripeChrome (Graphics& g, Rectangle<float> r, float scale)
{
    // mirror-chrome inset: bright sky, hard horizon, bright ground
    ColourGradient grad (Colour (0xffe9ecef), r.getX(), r.getY(), Colour (0xffd4d7da), r.getX(), r.getBottom(), false);
    grad.addColour (0.42, Colour (0xffb9bec4));
    grad.addColour (0.47, Colour (0xff7d838a));
    grad.addColour (0.55, Colour (0xffa9aeb4));
    grad.addColour (0.85, Colour (0xffd9dcdf));
    g.setGradientFill (grad);
    g.fillRoundedRectangle (r, 10.0f * scale);

    g.saveState();
    Path clip; clip.addRoundedRectangle (r, 10.0f * scale);
    g.reduceClipRegion (clip);
    for (float y = r.getY(); y < r.getBottom(); y += 2.0f * scale)
    {
        g.setColour (Colours::white.withAlpha (0.20f));
        g.fillRect (r.getX(), y, r.getWidth(), 1.0f * scale);
        g.setColour (Colours::black.withAlpha (0.035f));
        g.fillRect (r.getX(), y + 1.0f * scale, r.getWidth(), 1.0f * scale);
    }
    g.restoreState();

    // inset bevel
    g.setColour (Colours::black.withAlpha (0.45f));
    g.drawRoundedRectangle (r.translated (0, -0.5f * scale), 10.0f * scale, 1.2f * scale);
    g.setColour (Colours::white.withAlpha (0.7f));
    g.drawRoundedRectangle (r.translated (0, 1.0f * scale), 10.0f * scale, 1.0f * scale);
}

Font panelFont (float height, bool bold)
{
    // Lucida Grande where it exists (the period-correct face), else a close sans.
    static const String family = []
    {
        const auto names = Font::findAllTypefaceNames();
        for (auto n : { "Lucida Grande", "Lucida Sans", "Helvetica Neue", "Verdana", "DejaVu Sans" })
            if (names.contains (n)) return String (n);
        return Font::getDefaultSansSerifFontName();
    }();
    return Font (FontOptions (family, height, bold ? Font::bold : Font::plain));
}

void drawEngraved (Graphics& g, const String& text, Rectangle<float> area, const Font& font, Justification just, float depth)
{
    g.setFont (font);
    g.setColour (Colours::white.withAlpha (0.65f));
    g.drawText (text, area.translated (0, depth), just, false);
    g.setColour (Colour (0xff1b1712).withAlpha (0.88f));
    g.drawText (text, area, just, false);
}

//==============================================================================
KnobImages makeKnob (int S, uint32 seed, bool large)
{
    KnobImages k { Image (Image::ARGB, S, S, true), Image (Image::ARGB, S, S, true) };
    const float R = (float) S * 0.5f - 1.0f, c = (float) S * 0.5f;
    const float capR = large ? 0.74f : 0.70f;

    {
        Image::BitmapData bd (k.lighting, Image::BitmapData::writeOnly);
        for (int y = 0; y < S; ++y)
            for (int x = 0; x < S; ++x)
            {
                const float dx = ((float) x + 0.5f - c) / R, dy = ((float) y + 0.5f - c) / R;
                const float r = std::sqrt (dx * dx + dy * dy);
                const float a = jlimit (0.0f, 1.0f, (1.0f - r) * R + 0.5f);
                if (a <= 0.0f) continue;
                const float th = std::atan2 (dy, dx);
                float lum;
                if (r > capR + 0.03f)
                {
                    // skirt: a bevelled cone lit from the top-left
                    const float facing = -(dx * 0.55f + dy * 0.83f) / jmax (r, 0.001f);
                    lum = 0.46f + 0.34f * facing + 0.12f * std::cos (2.0f * th + 1.1f);
                    lum *= 0.78f + 0.22f * (1.0f - (r - capR) / (1.0f - capR));
                }
                else if (r > capR)
                    lum = 0.16f;                                  // seam between skirt and cap
                else
                {
                    // spun chrome cap: anisotropic two-lobe reflection + lathe rings
                    lum = 0.56f + 0.30f * std::cos (2.0f * (th + 0.75f)) + 0.08f * std::cos (4.0f * th + 0.3f);
                    lum -= 0.14f * r * r;
                    lum += 0.05f * (valueNoise (r * R * 0.9f, 0.5f, seed + 3) - 0.5f);
                }
                lum = jlimit (0.03f, 1.0f, lum);
                bd.setPixelColour (x, y, Colour::fromFloatRGBA (lum * 0.97f, lum * 0.985f, lum * 1.02f, a));
            }
    }

    // rotor: knurling + pointer groove, then wear (all of it turns with the knob)
    {
        Image::BitmapData bd (k.rotor, Image::BitmapData::writeOnly);
        const int ridges = large ? 44 : 32;
        for (int y = 0; y < S; ++y)
            for (int x = 0; x < S; ++x)
            {
                const float dx = ((float) x + 0.5f - c) / R, dy = ((float) y + 0.5f - c) / R;
                const float r = std::sqrt (dx * dx + dy * dy);
                if (r >= 1.0f || r < capR + 0.04f) continue;
                const float th = std::atan2 (dy, dx);
                const float ridge = std::cos (th * (float) ridges);
                if (ridge > 0.55f)
                    bd.setPixelColour (x, y, Colours::black.withAlpha (0.30f * (ridge - 0.55f) / 0.45f));
                else if (ridge < -0.7f)
                    bd.setPixelColour (x, y, Colours::white.withAlpha (0.18f));
            }
    }
    {
        Graphics g (k.rotor);
        const float w = R * (large ? 0.075f : 0.09f);
        const Rectangle<float> groove (c - w * 0.5f, c - R * capR * 0.96f, w, R * capR * (large ? 0.62f : 0.7f));
        g.setColour (Colours::white.withAlpha (0.55f));
        g.fillRoundedRectangle (groove.translated (w * 0.35f, w * 0.35f), w * 0.5f);
        g.setColour (Colour (0xff120f0c).withAlpha (0.92f));
        g.fillRoundedRectangle (groove, w * 0.5f);
        g.drawImageAt (wearOverlay (k.lighting, seed, { 1.1f, 1.2f, 1.0f, 0.0f, (float) S / (large ? 90.0f : 70.0f) }), 0, 0);
    }
    return k;
}

//==============================================================================
Image makeGel (int W, int H, uint32 seed, bool lit, bool pressed)
{
    Image img (Image::ARGB, W, H, true);
    const float rad = (float) H * 0.5f;
    {
        Image::BitmapData bd (img, Image::BitmapData::writeOnly);
        for (int y = 0; y < H; ++y)
            for (int x = 0; x < W; ++x)
            {
                // signed distance to the capsule
                const float px = (float) x + 0.5f, py = (float) y + 0.5f;
                const float cx = jlimit (rad, (float) W - rad, px);
                const float d = std::hypot (px - cx, py - rad) - (rad - 1.0f);
                const float a = jlimit (0.0f, 1.0f, 0.5f - d);
                if (a <= 0.0f) continue;
                const float t = py / (float) H;
                float lum = 0.26f + 0.62f * std::pow (t, 1.25f);
                if (pressed) lum *= 0.72f;
                float r = lum * 0.96f, g = lum * 0.98f, b = lum * 1.02f;
                if (d > -1.6f) { r *= 0.35f; g *= 0.35f; b *= 0.35f; }   // dark rim
                bd.setPixelColour (x, y, Colour::fromFloatRGBA (jmin (1.0f, r), jmin (1.0f, g), jmin (1.0f, b), a));
            }
    }
    ageInPlace (img, seed, { 0.75f, 0.8f, 0.7f, 0.0f, (float) H / 26.0f, false, 3.0f });
    {
        Graphics g (img);
        if (lit)
        {
            // dirty incandescent bulb behind the gel, shining through the grime
            Path cap; cap.addRoundedRectangle (1.5f, 1.5f, (float) W - 3.0f, (float) H - 3.0f, rad - 1.5f);
            ColourGradient bulb (Colour (0xffffc15a).withAlpha (0.92f), (float) W * 0.5f, (float) H * 0.85f,
                                 Colour (0xffb2470e).withAlpha (0.70f), (float) W * 0.5f, -(float) H * 0.4f, true);
            g.setGradientFill (bulb);
            g.fillPath (cap);
            // let a little of the corrosion read through the light
            g.setColour (Colour (0xff5a2a0c).withAlpha (0.12f));
            g.fillPath (cap);
        }
        // the gloss sits on top of everything, like a lacquer that survived
        const Rectangle<float> gloss ((float) H * 0.28f, (float) H * 0.07f, (float) W - (float) H * 0.56f, (float) H * 0.44f);
        ColourGradient gg (Colours::white.withAlpha (pressed ? 0.45f : 0.75f), 0, gloss.getY(),
                           Colours::white.withAlpha (0.08f), 0, gloss.getBottom(), false);
        g.setGradientFill (gg);
        g.fillRoundedRectangle (gloss, gloss.getHeight() * 0.5f);
    }
    return img;
}

void drawJewel (Graphics& g, Rectangle<float> r, Colour lamp, bool on)
{
    const auto c = r.getCentre();
    if (on)
    {
        ColourGradient glow (lamp.withAlpha (0.55f), c.x, c.y, lamp.withAlpha (0.0f), c.x, c.y + r.getHeight() * 1.2f, true);
        g.setGradientFill (glow);
        g.fillEllipse (r.expanded (r.getWidth() * 0.7f));
    }
    // chrome bezel
    ColourGradient bez (Colour (0xffeeeeee), r.getX(), r.getY(), Colour (0xff3a3632), r.getRight(), r.getBottom(), false);
    bez.addColour (0.5, Colour (0xff8d8780));
    g.setGradientFill (bez);
    g.fillEllipse (r);
    g.setColour (Colour (0xff6b4a2c).withAlpha (0.35f));        // tarnish on the bezel
    g.fillEllipse (r.reduced (r.getWidth() * 0.05f).translated (r.getWidth() * 0.06f, r.getWidth() * 0.06f));
    // glass
    const auto glass = r.reduced (r.getWidth() * 0.2f);
    const auto base = on ? lamp : lamp.darker (2.2f).withMultipliedSaturation (0.6f);
    ColourGradient gl (on ? lamp.brighter (0.9f) : base.brighter (0.25f), glass.getCentreX(), glass.getCentreY(),
                       base.darker (0.6f), glass.getRight(), glass.getBottom(), true);
    g.setGradientFill (gl);
    g.fillEllipse (glass);
    g.setColour (Colours::white.withAlpha (on ? 0.75f : 0.45f));
    g.fillEllipse (glass.getX() + glass.getWidth() * 0.18f, glass.getY() + glass.getHeight() * 0.1f,
                   glass.getWidth() * 0.4f, glass.getHeight() * 0.3f);
}

} // namespace y3003::ui
