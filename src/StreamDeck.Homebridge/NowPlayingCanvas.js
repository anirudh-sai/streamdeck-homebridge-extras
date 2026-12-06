// Drawing and networking for the Now Playing action.
// Plain JavaScript (imported from NowPlaying.fs) because it is mostly canvas calls.
// Every image is drawn on a canvas and sent to Stream Deck as one PNG.

import { helperFetch } from "./HelperAuth.js";
import { dolbyGlyph, speakerGlyph, wavesFor } from "./Glyphs.js";
import { dolbyArt } from "./DolbyMarks.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const REQUEST_TIMEOUT_MS = 4000;
const MISSING_IMAGE_RETRY_MS = 10 * 60 * 1000; // after a 404, e.g. an app with no App Store icon

const images = new Map(); // url -> Promise<ImageBitmap | null>

function trimBase(url) {
    return (url || "").trim().replace(/\/+$/, "");
}

function fetchWithTimeout(url, options) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    return helperFetch(url, { cache: "no-store", ...options, signal: controller.signal }).finally(() =>
        clearTimeout(timer),
    );
}

/**
 * Image from the helper, cached per URL. URLs carry a version, so a new item means a new URL.
 * A 404 (nothing to show) is remembered for a while; any other failure is retried on the next poll.
 */
function loadImage(url) {
    const cached = images.get(url);
    if (cached && !(cached.retryAt && Date.now() >= cached.retryAt)) return cached.promise;

    if (images.size > 60) images.clear();
    const entry = { retryAt: 0, promise: null };
    entry.promise = fetchWithTimeout(url)
        .then((response) => {
            if (response.status === 404) entry.retryAt = Date.now() + MISSING_IMAGE_RETRY_MS;
            return response.ok ? response.blob() : null;
        })
        .then((blob) => (blob ? createImageBitmap(blob) : null))
        .catch(() => null)
        .then((image) => {
            if (!image && !entry.retryAt) images.delete(url);
            return image;
        });
    images.set(url, entry);
    return entry.promise;
}

/**
 * Something playing or paused without a title (a live stream, e.g. F1 TV: the Apple TV names
 * no item, as the iPhone's player shows only LIVE): the app's name as the title, and "Live"
 * when it has no length, instead of "Nothing playing".
 */
function untitled(info) {
    if (info.title || (info.state !== "playing" && info.state !== "paused")) return info;
    return { ...info, title: info.app || "Playing", live: !info.total };
}

/** Current state from the helper. Never rejects: problems come back as flags. */
export async function fetchNowPlaying(baseUrl) {
    const base = trimBase(baseUrl);
    if (!base) return { configured: false };

    try {
        const response = await fetchWithTimeout(base + "/nowplaying");
        if (response.status === 401) return { configured: true, reachable: false, unauthorized: true };
        if (!response.ok) return { configured: true, reachable: false };
        return untitled({ configured: true, reachable: true, ...(await response.json()) });
    } catch (e) {
        return { configured: true, reachable: false };
    }
}

export function sendCommand(baseUrl, name) {
    const base = trimBase(baseUrl);
    if (!base) return;
    fetchWithTimeout(base + "/command/" + name, { method: "POST" }).catch((e) =>
        console.warn("Now Playing command failed", name, e),
    );
}

function formatTime(seconds) {
    if (seconds == null || !isFinite(seconds)) return "";
    const s = Math.max(0, Math.floor(seconds));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

/** Second line: "Series · S2 E4" for TV, the artist for music, else the album. */
function details(info) {
    if (info.series) {
        const episode = [
            info.season != null ? "S" + info.season : "",
            info.episode != null ? "E" + info.episode : "",
        ]
            .filter(Boolean)
            .join(" ");
        return episode ? `${info.series} · ${episode}` : info.series;
    }
    return info.artist || info.album || (info.live ? "Live" : "");
}

function progress(info) {
    if (!info.total) return null;
    return Math.min(1, Math.max(0, (info.position || 0) / info.total));
}

/** A message instead of media, or null when there is something to show. */
function statusMessage(info) {
    if (info.configured === false) return "Set the helper URL";
    if (info.unauthorized) return "Helper login wrong";
    if (!info.reachable) return "Helper offline";
    if (!info.connected) return "Apple TV not connected";
    if (!info.title || info.state === "idle" || info.state === "stopped") return "Nothing playing";
    return null;
}

/** Changes whenever the drawing would change, so unchanged frames are not re-sent. */
export function signature(info, width) {
    const p = progress(info);
    return [
        statusMessage(info),
        info.state,
        info.title,
        details(info),
        info.app,
        info.appId,
        info.artworkId,
        p == null ? "" : Math.floor(p * width),
        formatTime(info.position),
        volumeText(info),
        info.audioFormat || "",
        info.videoFormat || "",
    ].join("|");
}

// Drawing helpers ---------------------------------------------------------

const FORMAT_NAMES = {
    atmos: ["Dolby Atmos", "Atmos"],
    dolby: ["Dolby Audio", "Dolby"],
    vision: ["Dolby Vision", "Vision"],
    hires: ["Hi-Res Lossless", "Hi-Res"],
    lossless: ["Lossless", "Lossless"],
};

/** Apple Music's compact Lossless mark, as on its player (white on transparent, from its screen). */
const LOSSLESS_MARK_RATIO = 1.766;
const LOSSLESS_MARK = new Image();
LOSSLESS_MARK.src = "data:image/png;base64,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";

/** The Lossless mark, h tall, left edge x, centred on cy. Returns its width. */
function waveGlyph(ctx, x, cy, h) {
    const w = h * LOSSLESS_MARK_RATIO;
    if (LOSSLESS_MARK.complete && LOSSLESS_MARK.naturalWidth) {
        ctx.save();
        ctx.imageSmoothingQuality = "high";
        // Tinted with the current fill colour (gold for Hi-Res when only the glyph shows).
        if (ctx.fillStyle !== "#ffffff") {
            const [tint, t] = newCanvas(Math.ceil(w * 2), Math.ceil(h * 2));
            t.drawImage(LOSSLESS_MARK, 0, 0, tint.width, tint.height);
            t.globalCompositeOperation = "source-in";
            t.fillStyle = ctx.fillStyle;
            t.fillRect(0, 0, tint.width, tint.height);
            ctx.drawImage(tint, x, cy - h / 2, w, h);
        } else ctx.drawImage(LOSSLESS_MARK, x, cy - h / 2, w, h);
        ctx.restore();
    }
    return w;
}


/** Dolby Atmos, Dolby Audio or Dolby Vision: drawn with Dolby's marks. */
const isDolby = (format) => format === "atmos" || format === "dolby" || format === "vision";

/**
 * Frosted glass, as Apple's material: the artwork under the tile blurred and darkened, then a
 * faint light tint, so a mark on it stays legible on busy or light artwork.
 */
function frostedTile(ctx, x, y, w, h) {
    ctx.save();
    roundedPath(ctx, x, y, w, h, h * 0.24);
    ctx.clip();
    ctx.filter = `blur(${Math.max(2, h * 0.25)}px)`;
    ctx.drawImage(ctx.canvas, x, y, w, h, x, y, w, h);
    ctx.filter = "none";
    ctx.fillStyle = "rgba(0,0,0,0.5)";
    ctx.fillRect(x, y, w, h);
    ctx.fillStyle = "rgba(255,255,255,0.12)";
    ctx.fillRect(x, y, w, h);
    ctx.restore();
}

/** The word after a compact Dolby mark ("Atmos", "Audio"), if the mark has one. */
function drawArtWord(ctx, mark, x, y, h) {
    if (!mark.text) return;
    ctx.font = mark.text.font;
    ctx.fillStyle = "#ffffff";
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    ctx.fillText(mark.text.text, x + mark.text.x, y + h / 2 + 0.5);
}

/** The badge's text and width: the full name, or the short one when it does not fit maxWidth. */
function formatBadgeSize(ctx, format, h, short, maxWidth) {
    const names = FORMAT_NAMES[format];
    if (!names) return null;
    if (isDolby(format)) {
        // Keys and tiles (h 18 and up) put it on a frosted tile, as Lossless, to read on any artwork.
        const mark = dolbyArt(ctx, format, h, maxWidth, h >= 18);
        if (mark) return { art: mark, w: mark.w, tiled: h >= 18 };
    }
    // Dolby Atmos in a rounded geometric face like Dolby's wordmark, slightly larger and lighter.
    const font =
        isDolby(format)
            ? `500 ${Math.max(10, Math.round(h * 0.58))}px "Avenir Next", Avenir, "Century Gothic", ${FONT}`
            : `500 ${Math.max(9, Math.round(h * 0.52))}px ${FONT}`;
    ctx.font = font;
    const glyphH = Math.max(h * (isDolby(format) ? 0.46 : 0.46), isDolby(format) ? 7 : 8);
    const glyphW = isDolby(format) ? glyphH * 1.2 + glyphH * 0.32 : glyphH * LOSSLESS_MARK_RATIO;
    const pad = isDolby(format) ? h * 0.1 : h * 0.38;
    const width = (text) => (text ? pad + glyphW + h * 0.22 + ctx.measureText(text).width + pad : pad + glyphW + pad);
    let text = names[short ? 1 : 0];
    if (maxWidth !== undefined && width(text) > maxWidth) text = names[1];
    // Still too wide: the glyph alone (Hi-Res in gold, to tell it from Lossless).
    if (maxWidth !== undefined && width(text) > maxWidth) text = "";
    return { text, font, glyphH, pad, w: width(text) };
}


/** Width the badge takes (0: no format). */
function formatBadgeWidth(ctx, format, h, short, maxWidth) {
    const size = formatBadgeSize(ctx, format, h, short, maxWidth);
    return size ? size.w : 0;
}

/**
 * The playing format as a badge (glyph and name on a dark pill), h tall at y, ending at
 * `right` (or starting at `left`). short: the short names; maxWidth: short ones when the full
 * name does not fit. Returns its width (0: none).
 */
function drawFormatBadge(ctx, format, y, h, { left, right, short, maxWidth }) {
    const size = formatBadgeSize(ctx, format, h, short, maxWidth);
    if (!size) return 0;
    const { text, font, glyphH, pad, w, art, tiled } = size;
    const x = left !== undefined ? left : right - w;
    ctx.save();
    if (art && tiled) {
        frostedTile(ctx, x, y, w, h);
        ctx.shadowColor = "rgba(0,0,0,0.6)";
        ctx.shadowBlur = Math.max(2, h * 0.12);
        ctx.drawImage(art.art.image, x + art.art.x, y + art.art.y, art.art.w, art.art.h);
        drawArtWord(ctx, art, x, y, h);
        ctx.restore();
        return w;
    }
    if (art) {
        // Dolby's artwork on the dial strip: no tile, a soft dark glow and shadow behind it.
        const glow = ctx.createRadialGradient(x + w / 2, y + h / 2, 0, x + w / 2, y + h / 2, Math.max(w, h) * 0.6);
        glow.addColorStop(0, "rgba(0,0,0,0.45)");
        glow.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = glow;
        ctx.fillRect(x - h * 0.4, y - h * 0.4, w + h * 0.8, h * 1.8);
        ctx.shadowColor = "rgba(0,0,0,0.8)";
        ctx.shadowBlur = Math.max(2, h * 0.18);
        ctx.globalAlpha = 0.92;
        ctx.drawImage(art.art.image, x + art.art.x, y + art.art.y, art.art.w, art.art.h);
        drawArtWord(ctx, art, x, y, h);
        ctx.restore();
        return w;
    }
    // As Apple Music's player draws them: Lossless on a soft translucent tile (no outline),
    // Dolby Atmos as the logo and name alone. A faint shadow keeps both legible on artwork.
    if (!isDolby(format)) {
        frostedTile(ctx, x, y, w, h);
    } else {
        // Dolby Atmos has no tile: a soft dark glow behind it instead.
        ctx.save();
        const glow = ctx.createRadialGradient(x + w / 2, y + h / 2, 0, x + w / 2, y + h / 2, w * 0.6);
        glow.addColorStop(0, "rgba(0,0,0,0.45)");
        glow.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = glow;
        ctx.fillRect(x - h * 0.4, y - h * 0.4, w + h * 0.8, h * 1.8);
        ctx.restore();
    }
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = Math.max(2, h * 0.18);
    ctx.fillStyle = !text && format === "hires" ? "#ffd54f" : "#ffffff";
    ctx.globalAlpha = isDolby(format) ? 0.85 : 0.95;
    const cy = y + h / 2;
    const gw = isDolby(format) ? dolbyGlyph(ctx, x + pad, cy, glyphH) : waveGlyph(ctx, x + pad, cy, glyphH);
    ctx.font = font;
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    if (isDolby(format)) ctx.fillStyle = "rgba(235,235,235,1)";
    const textX = x + pad + gw + h * (isDolby(format) ? 0.16 : 0.22);
    if (text && isDolby(format) && text.startsWith("Dolby ")) {
        // The Dolby lockup: "Dolby" a weight heavier than "Atmos".
        const heavy = font;
        const light = font.replace(/^500 /, "400 ");
        ctx.font = heavy;
        ctx.fillText("Dolby ", textX, cy + 0.5);
        const dolbyW = ctx.measureText("Dolby ").width;
        ctx.font = light;
        ctx.fillText(text.slice(6), textX + dolbyW, cy + 0.5);
    } else if (text) ctx.fillText(text, textX, cy + 0.5);
    ctx.restore();
    return w;
}

function roundedPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
    else ctx.rect(x, y, w, h);
}

function drawCover(ctx, image, x, y, w, h, r) {
    ctx.save();
    roundedPath(ctx, x, y, w, h, r);
    ctx.clip();
    const scale = Math.max(w / image.width, h / image.height);
    const dw = image.width * scale;
    const dh = image.height * scale;
    ctx.drawImage(image, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
    ctx.restore();
}

/** Grey tile with the first letter, for apps without an App Store icon. */
function drawLetterTile(ctx, x, y, size, name) {
    ctx.fillStyle = "#3d3d3d";
    roundedPath(ctx, x, y, size, size, size * 0.22);
    ctx.fill();
    ctx.fillStyle = "#e0e0e0";
    ctx.font = `bold ${Math.round(size * 0.5)}px ${FONT}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(((name || "?").trim()[0] || "?").toUpperCase(), x + size / 2, y + size / 2 + 1);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
}

function drawAppIcon(ctx, icon, x, y, size, name) {
    if (icon) drawCover(ctx, icon, x, y, size, size, size * 0.22);
    else drawLetterTile(ctx, x, y, size, name);
}

function fitText(ctx, text, maxWidth) {
    if (!text) return "";
    if (ctx.measureText(text).width <= maxWidth) return text;
    let lo = 0;
    let hi = text.length;
    while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        if (ctx.measureText(text.slice(0, mid) + "…").width <= maxWidth) lo = mid;
        else hi = mid - 1;
    }
    return text.slice(0, lo) + "…";
}

/** Dark halo under text and bars, so they stay readable on any Stream Deck background. */
function withShadow(ctx, draw) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,1)";
    ctx.shadowBlur = 2;
    draw();
    draw(); // second pass makes the halo dense enough for light backgrounds
    ctx.restore();
}

function drawText(ctx, text, x, y, maxWidth, font, color) {
    ctx.font = font;
    ctx.fillStyle = color;
    withShadow(ctx, () => ctx.fillText(fitText(ctx, text, maxWidth), x, y));
}

function drawPauseGlyph(ctx, cx, cy, size) {
    const w = size * 0.28;
    const gap = size * 0.18;
    ctx.fillStyle = "rgba(255,255,255,0.95)";
    roundedPath(ctx, cx - gap / 2 - w, cy - size / 2, w, size, 2);
    ctx.fill();
    roundedPath(ctx, cx + gap / 2, cy - size / 2, w, size, 2);
    ctx.fill();
}

function drawBar(ctx, x, y, w, h, fraction) {
    withShadow(ctx, () => {
        ctx.fillStyle = "rgba(0,0,0,0.55)";
        roundedPath(ctx, x, y, w, h, h / 2);
        ctx.fill();
    });
    ctx.fillStyle = "#ffffff";
    roundedPath(ctx, x, y, Math.max(h, w * fraction), h, h / 2);
    ctx.fill();
}

async function loadImages(info, base) {
    return Promise.all([
        info.artworkId ? loadImage(`${base}/artwork?v=${encodeURIComponent(info.artworkId)}`) : null,
        info.appId ? loadImage(`${base}/appicon?v=${encodeURIComponent(info.appId)}`) : null,
    ]);
}

/** Transparent canvas, so the image sits on the Stream Deck's own background like other actions. */
function newCanvas(width, height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    return [canvas, canvas.getContext("2d")];
}

/** "48%" (drawn after a speaker glyph), "Muted", "Update helper", or "" when the helper has no volume (no LG TV on). */
function volumeText(info) {
    if (info.muted) return "Muted";
    if (typeof info.volume === "number") return `${Math.round(info.volume)}%`;
    // Helpers before 1.18.2 send no version and no volume: say so instead of showing nothing.
    if (!info.helperVersion) return "Update helper";
    return "";
}

/** Clears a rounded area to transparent, e.g. a gap around a badge. */
function cutOut(ctx, x, y, w, h, r) {
    ctx.save();
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = "#000000";
    roundedPath(ctx, x, y, w, h, r);
    ctx.fill();
    ctx.restore();
}

// Dial strip (200 x 100) --------------------------------------------------

const TITLE_X = 78;
const TITLE_W = 200 - TITLE_X - 6;
const TITLE_FONT = `bold 15px ${FONT}`;
const SCROLL_HOLD_MS = 1200; // title sits still this long before scrolling
const SCROLL_GAP = 36; // space between the end of the title and its repeat
// Even steps of whole pixels (30 px a second): a late frame slows the scroll a little rather
// than making it jump. 10 frames a second: about what Stream Deck shows evenly (faster, it
// drops some, and the title stutters).
const SCROLL_FRAME_MS = 100;
const SCROLL_STEP = 3;
const SCROLL_HOLD_TICKS = Math.ceil(SCROLL_HOLD_MS / SCROLL_FRAME_MS);

// Scrolling frames: everything but the title is drawn once (it changes about once a second,
// with the progress), and the title once into a strip with its repeat; a frame only stacks the
// two, so each one is quick and the scroll keeps an even pace.
const SCROLL_PAD = 6; // room for the title's halo in its strip
const scrollLayers = new Map(); // key -> canvas (backgrounds and title strips)

function cachedLayer(key, draw) {
    let layer = scrollLayers.get(key);
    if (!layer) {
        if (scrollLayers.size > 12) scrollLayers.clear();
        layer = draw();
        scrollLayers.set(key, layer);
    }
    return layer;
}

/** The title and its repeat (repeatAt further on), white with its halo, baseline at y. */
function titleStrip(title, font, h, y, repeatAt) {
    return cachedLayer(`strip|${font}|${h}|${y}|${repeatAt}|${title}`, () => {
        const [canvas, ctx] = newCanvas(Math.ceil(repeatAt * 2 + SCROLL_PAD * 2), h);
        ctx.font = font;
        ctx.fillStyle = "#ffffff";
        withShadow(ctx, () => {
            ctx.fillText(title, SCROLL_PAD, y);
            ctx.fillText(title, SCROLL_PAD + repeatAt, y);
        });
        return canvas;
    });
}

/** A scroll frame: the background, then the strip shifted left by offset (whole pixels), clipped to the column. */
function scrollFrame(bg, strip, x, top, w, h, offset) {
    const [canvas, ctx] = newCanvas(bg.width, bg.height);
    ctx.drawImage(bg, 0, 0);
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, top, w, h);
    ctx.clip();
    ctx.drawImage(strip, x - SCROLL_PAD - Math.round(offset), top);
    ctx.restore();
    return canvas;
}

/** Dial strip, with the title shifted left by titleOffset pixels (0 = static, ellipsised). */
function drawDial(info, art, icon, titleOffset) {
    if (titleOffset > 0 && !statusMessage(info)) {
        const bg = cachedLayer(`dial|${signature(info, 200)}|${!!art}|${!!icon}`, () => drawDialCanvas(info, art, icon, null));
        const ctx = document.createElement("canvas").getContext("2d");
        ctx.font = TITLE_FONT;
        const repeatAt = ctx.measureText(info.title).width + SCROLL_GAP;
        const strip = titleStrip(info.title, TITLE_FONT, 30, 21, repeatAt);
        return scrollFrame(bg, strip, TITLE_X, 0, TITLE_W + 4, 30, titleOffset).toDataURL("image/png");
    }
    return drawDialCanvas(info, art, icon, titleOffset).toDataURL("image/png");
}

/** The dial strip as a canvas; titleOffset null: without the title (a scroll's background). */
function drawDialCanvas(info, art, icon, titleOffset) {
    const [canvas, ctx] = newCanvas(200, 100);

    const message = statusMessage(info);
    if (message) {
        if (info.app) drawAppIcon(ctx, icon, 10, 26, 48, info.app);
        const x = info.app ? 70 : 12;
        drawText(ctx, info.app || "Apple TV", x, 45, 200 - x - 8, `bold 15px ${FONT}`, "#ffffff");
        drawText(ctx, message, x, 65, 200 - x - 8, `13px ${FONT}`, "#9e9e9e");
        return canvas;
    }

    // Artwork, or the app icon when the item has none.
    const size = 62;
    const ax = 6;
    const ay = 6;
    if (art) drawCover(ctx, art, ax, ay, size, size, 6);
    else drawAppIcon(ctx, icon, ax, ay, size, info.app || info.title);

    if (info.state !== "playing") {
        ctx.fillStyle = "rgba(0,0,0,0.5)";
        roundedPath(ctx, ax, ay, size, size, 6);
        ctx.fill();
        drawPauseGlyph(ctx, ax + size / 2, ay + size / 2, 22);
    }

    if (art) {
        // App badge on the artwork's corner, with a transparent gap to separate it.
        const b = 22;
        const bx = ax + size - b + 5;
        const by = ay + size - b + 5;
        cutOut(ctx, bx - 2, by - 2, b + 4, b + 4, 7);
        drawAppIcon(ctx, icon, bx, by, b, info.app);
    }

    // Text spans the artwork's height (y 6-68): title at the top, app name at the bottom.
    if (titleOffset !== null) drawText(ctx, info.title, TITLE_X, 21, TITLE_W, TITLE_FONT, "#ffffff");
    const second = details(info);
    if (second) drawText(ctx, second, TITLE_X, 42, TITLE_W, `13px ${FONT}`, "#e6e6e6");
    // App name, with the TV volume at the right end of the same line.
    const appY = second ? 64 : 42;
    const volume = volumeText(info);
    let volumeWidth = 0;
    if (volume) {
        const volumeFont = `bold 12px ${FONT}`;
        ctx.font = volumeFont;
        const color = info.muted ? "#ff8a80" : typeof info.volume === "number" ? "#ffffff" : "#9e9e9e";
        const textWidth = Math.min(ctx.measureText(volume).width, TITLE_W - 46);
        ctx.textAlign = "right";
        drawText(ctx, volume, 194, appY, TITLE_W - 46, volumeFont, color);
        ctx.textAlign = "left";
        // A speaker glyph (waves by level, a slash when muted) before a number or "Muted".
        let glyphWidth = 0;
        if (typeof info.volume === "number" || info.muted)
            glyphWidth = speakerGlyph(ctx, 194 - textWidth - 3 - 12, appY - 4, 12, color, wavesFor(info.volume), info.muted) + 3;
        volumeWidth = textWidth + glyphWidth + 5;
    }
    // The playing format (Lossless, Dolby Atmos) right after the app name.
    // The app name keeps its full width; the badge takes what is left, down to its glyph.
    ctx.font = `12px ${FONT}`;
    const appFull = ctx.measureText(info.app || "").width;
    const badgeRoom = TITLE_W - volumeWidth - appFull - 4;
    const badgeWidth = formatBadgeWidth(ctx, info.audioFormat, 14, true, Math.max(badgeRoom, 0));
    // With a badge the app name fits in full (the badge only takes what the name leaves).
    const appRoom = badgeWidth ? appFull : TITLE_W - volumeWidth;
    ctx.font = `12px ${FONT}`;
    const appWidth = Math.min(ctx.measureText(info.app || "").width, appRoom);
    drawText(ctx, info.app || "", TITLE_X, appY, appRoom, `12px ${FONT}`, "#c8c8c8");
    if (badgeWidth)
        drawFormatBadge(ctx, info.audioFormat, appY - 11, 14, { left: TITLE_X + appWidth + (info.app ? 4 : 0), short: true, maxWidth: Math.max(badgeRoom, 0) });

    const p = progress(info);
    if (p != null) {
        drawBar(ctx, 6, 78, 188, 5, p);
        drawText(ctx, formatTime(info.position), 6, 96, 90, `11px ${FONT}`, "#d0d0d0");
        ctx.textAlign = "right";
        drawText(ctx, "-" + formatTime(info.total - (info.position || 0)), 194, 96, 90, `11px ${FONT}`, "#d0d0d0");
        ctx.textAlign = "left";
    }

    return canvas;
}

/** How far the title must travel to come back round to the start, or 0 if it fits. */
function scrollDistance(title) {
    if (!title) return 0;
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = TITLE_FONT;
    const width = ctx.measureText(title).width;
    return width > TITLE_W ? width + SCROLL_GAP : 0;
}

/** Timer that keeps running in the hidden plugin page (see startTicker in PluginAgent.fs). */
function workerTicker(ms, onTick) {
    try {
        const src = "setInterval(function () { postMessage(0); }, " + ms + ");";
        const url = URL.createObjectURL(new Blob([src], { type: "text/javascript" }));
        const worker = new Worker(url);
        worker.onmessage = onTick;
        return () => {
            worker.terminate();
            URL.revokeObjectURL(url);
        };
    } catch (e) {
        const id = setInterval(onTick, ms);
        return () => clearInterval(id);
    }
}

// Per dial: the title last shown, and the one-off scroll if it is running.
const lastTitles = new Map(); // context -> title
const scrolls = new Map(); // context -> { info, base, started, distance, onFrame, stop, busy }

// Timing of the last scrolls, for the log: gaps between frames and render times.
let scrollStats = [];
function statFrame(scroll, renderMs) {
    const now = Date.now();
    const st = scroll.stat || (scroll.stat = { first: now, last: 0, gaps: [], renders: [], lates: [] });
    if (st.last) st.gaps.push(now - st.last);
    if (st.last && now - st.last > SCROLL_FRAME_MS * 1.5) st.lates.push(`${((now - st.first) / 1000).toFixed(1)}s:${now - st.last}`);
    st.last = now;
    st.renders.push(renderMs);
}
function statDone(kind, scroll) {
    const st = scroll.stat;
    if (!st || !st.gaps.length) return;
    const avg = (a) => Math.round(a.reduce((x, y) => x + y, 0) / a.length);
    const sorted = [...st.gaps].sort((a, b) => a - b);
    scrollStats.push(`${kind} scroll: ${st.renders.length} frames, gap avg ${avg(st.gaps)} ms p90 ${sorted[Math.floor(sorted.length * 0.9)]} max ${sorted[sorted.length - 1]}, late ${st.lates.length} [${st.lates.join(" ")}], render avg ${avg(st.renders)} max ${Math.max(...st.renders)} ms`);
}
/**
 * A title is moving on this dial or cover key: its frames come from the scroll alone (a
 * regular redraw, posted late, would put the title back a step).
 */
export function isScrolling(context) {
    const dial = scrolls.get(context);
    if (dial && dial.offset > 0) return true;
    return !!(tileScroll && tileScroll.offset > 0 && tileScroll.keys.has(context));
}

export function takeScrollStats() {
    const out = scrollStats.join(" / ");
    scrollStats = [];
    return out;
}

function scrollOffset(scroll) {
    return scroll.offset;
}

function stopScroll(context) {
    const scroll = scrolls.get(context);
    if (scroll) {
        scroll.stop();
        scrolls.delete(context);
    }
}

async function scrollTick(context) {
    const scroll = scrolls.get(context);
    if (!scroll || scroll.busy) return;
    scroll.busy = true;
    try {
        if (scroll.hold > 0) {
            scroll.hold--;
            return;
        }
        scroll.offset = Math.min(scroll.distance, scroll.offset + SCROLL_STEP);
        const offset = scroll.offset;
        const done = offset >= scroll.distance;
        if (done) stopScroll(context);
        const t0 = performance.now();
        const [art, icon] = await loadImages(scroll.info, scroll.base);
        // Once round, the title is drawn static (ellipsised) again and stays that way.
        const frame = drawDial(scroll.info, art, icon, done ? 0 : offset);
        statFrame(scroll, Math.round(performance.now() - t0));
        if (done) statDone("dial", scroll);
        scroll.onFrame(frame);
    } finally {
        scroll.busy = false;
    }
}

/**
 * Dial strip for one dial. When a new title is too long to fit, it scrolls through
 * once (frames go to onFrame), then stays static. Returns the frame for now.
 */
export async function renderDial(info, baseUrl, context, onFrame) {
    const base = trimBase(baseUrl);
    const [art, icon] = info.reachable ? await loadImages(info, base) : [null, null];

    const showing = statusMessage(info) ? null : info.title;
    if (showing !== lastTitles.get(context)) {
        lastTitles.set(context, showing);
        stopScroll(context);
        const distance = scrollDistance(showing);
        if (distance > 0 && onFrame) {
            const scroll = { info, base, offset: 0, hold: SCROLL_HOLD_TICKS, distance, onFrame, busy: false, stop: () => {} };
            scroll.stop = workerTicker(SCROLL_FRAME_MS, () => scrollTick(context));
            scrolls.set(context, scroll);
        }
    }

    const scroll = scrolls.get(context);
    if (scroll) {
        scroll.info = info; // keep progress and play state current while scrolling
        return drawDial(info, art, icon, scrollOffset(scroll));
    }
    return drawDial(info, art, icon, 0);
}

/** Stops a dial's (or cover key's) scroll and forgets its title, e.g. when it disappears. */
export function forgetDial(context) {
    stopScroll(context);
    lastTitles.delete(context);
    stopTileScroll(context);
    lastTileTitles.delete(context);
}

// Key (144 x 144) ---------------------------------------------------------

/** Key: full-bleed artwork, app badge, title and details over a fade, progress along the bottom. */
export async function renderKey(info, baseUrl) {
    const base = trimBase(baseUrl);
    const [art, icon] = info.reachable ? await loadImages(info, base) : [null, null];
    const [canvas, ctx] = newCanvas(144, 144);

    const message = statusMessage(info);
    if (message) {
        drawAppIcon(ctx, icon, 44, 18, 56, info.app || "Apple TV");
        ctx.textAlign = "center";
        drawText(ctx, info.app || "Apple TV", 72, 100, 136, `bold 17px ${FONT}`, "#ffffff");
        drawText(ctx, message, 72, 122, 136, `14px ${FONT}`, "#9e9e9e");
        ctx.textAlign = "left";
        return canvas.toDataURL("image/png");
    }

    if (art) drawCover(ctx, art, 0, 0, 144, 144, 0);
    else drawAppIcon(ctx, icon, 32, 14, 80, info.app || info.title);

    const fade = ctx.createLinearGradient(0, 64, 0, 144);
    fade.addColorStop(0, "rgba(0,0,0,0)");
    fade.addColorStop(1, "rgba(0,0,0,0.9)");
    ctx.fillStyle = fade;
    ctx.fillRect(0, 64, 144, 80);

    if (art) drawAppIcon(ctx, icon, 6, 6, 28, info.app);
    drawFormatBadge(ctx, info.audioFormat, 8, 20, { right: 138, maxWidth: 130 });
    if (info.state !== "playing") drawPauseGlyph(ctx, 72, 60, 30);

    drawText(ctx, info.title, 7, 114, 130, `bold 17px ${FONT}`, "#ffffff");
    drawText(ctx, details(info), 7, 131, 130, `13px ${FONT}`, "#d0d0d0");

    const p = progress(info);
    if (p != null) {
        ctx.fillStyle = "#3a3a3a";
        ctx.fillRect(0, 139, 144, 5);
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 139, 144 * p, 5);
    }

    return canvas.toDataURL("image/png");
}

// Keys with a role: a quarter of a 2 x 2 cover, or a transport button ------

const TILES = { tl: [0, 0], tr: [144, 0], bl: [0, 144], br: [144, 144] };

/**
 * Signature for a key with its display setting. Tiles change with the whole cover
 * (progress measured across two keys); buttons only with what their icon shows.
 */
export function keySignature(info, display, command, seconds) {
    if (display === "button") {
        const idle = statusMessage(info) != null;
        return ["button", command, seconds, command === "play_pause" ? info.state : "", idle].join("|");
    }
    return [display, signature(info, display in TILES ? 288 : 144)].join("|");
}

// The 2 x 2 cover's title runs across both bottom keys: a new title too long to fit scrolls
// through once, as on the dial, then stays still. Both keys share one start, so they move
// together.
const TILE_TITLE_X = 12;
const TILE_TITLE_W = 264;
const TILE_TITLE_FONT = `bold 30px ${FONT}`;
const TILE_STEP = 6; // cover pixels a frame (3 on a key)
// One scroll for the cover: its bottom keys (keys) move in step, frame by frame.
let tileScroll = null; // { title, distance, offset, hold, keys: Map(context -> { info, base, part, onFrame }), stop, busy }
const lastTileTitles = new Map(); // context -> title

function tileDistance(title) {
    if (!title) return 0;
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = TILE_TITLE_FONT;
    const width = ctx.measureText(title).width;
    return width > TILE_TITLE_W ? width + SCROLL_GAP * 2 : 0;
}

function tileOffset(title) {
    return tileScroll && tileScroll.title === title ? tileScroll.offset : 0;
}

function stopTileScroll(context) {
    if (!tileScroll) return;
    tileScroll.keys.delete(context);
    if (tileScroll.keys.size === 0) {
        tileScroll.stop();
        tileScroll = null;
    }
}

async function tileTick() {
    const scroll = tileScroll;
    if (!scroll || scroll.busy) return;
    if (scroll.hold > 0) {
        scroll.hold--;
        return;
    }
    scroll.busy = true;
    try {
        scroll.offset = Math.min(scroll.distance, scroll.offset + TILE_STEP);
        const done = scroll.offset >= scroll.distance;
        if (done) {
            scroll.stop();
            if (tileScroll === scroll) tileScroll = null;
        }
        const keys = [...scroll.keys.values()];
        const t0 = performance.now();
        const frames = await Promise.all(keys.map((k) => renderTile(k.info, k.base, k.part, done ? 0 : scroll.offset)));
        statFrame(scroll, Math.round(performance.now() - t0));
        if (done) statDone("cover", scroll);
        keys.forEach((k, i) => k.onFrame(frames[i]));
    } finally {
        scroll.busy = false;
    }
}

/** Image for a Now Playing key, following its display setting. onFrame: a cover key's scroll frames. */
export async function renderKeyFor(info, baseUrl, display, command, seconds, context, onFrame) {
    if (display === "button") return drawButton(command, seconds, info);
    if (display in TILES) {
        const part = TILES[display];
        const showing = statusMessage(info) ? null : info.title;
        // Only the bottom keys show the title.
        if (context && onFrame && part[1] === 144 && showing !== lastTileTitles.get(context)) {
            lastTileTitles.set(context, showing);
            stopTileScroll(context);
            const distance = tileDistance(showing);
            if (distance > 0) {
                // A new title (or the same one played again): a new scroll; the other bottom
                // key joins it.
                if (!tileScroll || tileScroll.title !== showing) {
                    if (tileScroll) tileScroll.stop();
                    const scroll = { title: showing, distance, offset: 0, hold: SCROLL_HOLD_TICKS, keys: new Map(), busy: false, stop: () => {} };
                    scroll.stop = workerTicker(SCROLL_FRAME_MS, tileTick);
                    tileScroll = scroll;
                }
                tileScroll.keys.set(context, { info, base: baseUrl, part, onFrame });
            }
        }
        const key = context && tileScroll ? tileScroll.keys.get(context) : null;
        if (key) key.info = info; // keep progress and play state current while scrolling
        return renderTile(info, baseUrl, part, key ? tileOffset(info.title) : 0);
    }
    return renderKey(info, baseUrl);
}

/** The whole 288 x 288 cover for a 2 x 2 block of keys, cut down to one key. */
async function renderTile(info, baseUrl, [sx, sy], titleOffset = 0) {
    const base = trimBase(baseUrl);
    const [art, icon] = info.reachable ? await loadImages(info, base) : [null, null];
    let big;
    if (titleOffset > 0 && !statusMessage(info)) {
        const bg = cachedLayer(`tile|${signature(info, 288)}|${info.videoFormat || ""}|${!!art}|${!!icon}`, () => drawCoverCanvas(info, art, icon, null));
        const ctx = document.createElement("canvas").getContext("2d");
        ctx.font = TILE_TITLE_FONT;
        const repeatAt = ctx.measureText(info.title).width + SCROLL_GAP * 2;
        const strip = titleStrip(info.title, TILE_TITLE_FONT, 50, 40, repeatAt);
        big = scrollFrame(bg, strip, TILE_TITLE_X, 200, TILE_TITLE_W + 4, 50, titleOffset);
    } else {
        big = drawCoverCanvas(info, art, icon, titleOffset);
    }

    const [canvas, key] = newCanvas(144, 144);
    key.drawImage(big, sx, sy, 144, 144, 0, 0, 144, 144);
    return canvas.toDataURL("image/png");
}

/** The whole 288 x 288 cover; titleOffset null: without the title (a scroll's background). */
function drawCoverCanvas(info, art, icon, titleOffset) {
    const [big, ctx] = newCanvas(288, 288);

    const message = statusMessage(info);
    if (message) {
        drawAppIcon(ctx, icon, 94, 50, 100, info.app || "Apple TV");
        ctx.textAlign = "center";
        drawText(ctx, info.app || "Apple TV", 144, 196, 260, `bold 26px ${FONT}`, "#ffffff");
        drawText(ctx, message, 144, 230, 260, `21px ${FONT}`, "#9e9e9e");
        ctx.textAlign = "left";
    } else {
        if (art) drawCover(ctx, art, 0, 0, 288, 288, 0);
        else drawAppIcon(ctx, icon, 69, 30, 150, info.app || info.title);

        const fade = ctx.createLinearGradient(0, 160, 0, 288);
        fade.addColorStop(0, "rgba(0,0,0,0)");
        fade.addColorStop(1, "rgba(0,0,0,0.9)");
        ctx.fillStyle = fade;
        ctx.fillRect(0, 160, 288, 128);

        // App badge on the top-left key, pause sign on the top-right key.
        if (art) drawAppIcon(ctx, icon, 10, 10, 40, info.app);
        const paused = info.state !== "playing";
        if (paused) {
            withShadow(ctx, () => drawPauseGlyph(ctx, 258, 30, 24));
        }
        // The playing format (Lossless, Dolby Atmos) on the top-right key, left of a pause sign.
        // Right aligned; Dolby's wider logo may take up to nearly the key's full width (144-288).
        // Video (no sound format): Dolby Vision when the TV plays it, drawn as Dolby Atmos is.
        const format = info.audioFormat || (info.videoFormat === "dv" ? "vision" : "");
        drawFormatBadge(ctx, format, 14, 26, { right: paused ? 236 : 278, maxWidth: paused ? 88 : 130 });

        // Title and details run across both bottom keys.
        if (titleOffset !== null) drawText(ctx, info.title, TILE_TITLE_X, 240, TILE_TITLE_W, TILE_TITLE_FONT, "#ffffff");
        drawText(ctx, details(info), 12, 268, 264, `22px ${FONT}`, "#d0d0d0");

        const p = progress(info);
        if (p != null) {
            ctx.fillStyle = "#3a3a3a";
            ctx.fillRect(0, 280, 288, 8);
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 280, 288 * p, 8);
        }
    }

    return big;
}

/** Circular arrow with the seconds inside, like the Apple TV remote's skip buttons. */
function drawSkip(ctx, forward, seconds) {
    const cx = 72;
    const cy = 74;
    const r = 40;
    ctx.save();
    if (!forward) {
        ctx.translate(144, 0);
        ctx.scale(-1, 1);
    }
    // The arc runs clockwise from about one o'clock round to the top, and the arrowhead
    // sits at the end of that sweep, pointing on clockwise (the mirror image for back).
    const start = -Math.PI * 0.3;
    const end = Math.PI * 1.47;
    ctx.lineWidth = 8;
    ctx.lineCap = "round";
    ctx.strokeStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(cx, cy, r, start, end);
    ctx.stroke();
    const ex = cx + r * Math.cos(end);
    const ey = cy + r * Math.sin(end);
    const dx = -Math.sin(end); // clockwise tangent at the end of the arc
    const dy = Math.cos(end);
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.moveTo(ex + dx * 16, ey + dy * 16);
    ctx.lineTo(ex - dx * 6 - dy * 14, ey - dy * 6 + dx * 14);
    ctx.lineTo(ex - dx * 6 + dy * 14, ey - dy * 6 - dx * 14);
    ctx.closePath();
    ctx.fill();
    ctx.restore();

    ctx.fillStyle = "#ffffff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `bold ${seconds >= 100 ? 24 : 32}px ${FONT}`;
    ctx.fillText(String(seconds), cx, cy + 2);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
}

/** |◀ or ▶| */
function drawTrackSkip(ctx, forward) {
    ctx.save();
    if (!forward) {
        ctx.translate(144, 0);
        ctx.scale(-1, 1);
    }
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.moveTo(44, 42);
    ctx.lineTo(90, 72);
    ctx.lineTo(44, 102);
    ctx.closePath();
    ctx.fill();
    roundedPath(ctx, 92, 42, 10, 60, 3);
    ctx.fill();
    ctx.restore();
}

function drawPlay(ctx) {
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.moveTo(52, 38);
    ctx.lineTo(106, 72);
    ctx.lineTo(52, 106);
    ctx.closePath();
    ctx.fill();
}

/** Transport button. Dimmed while nothing is playing, so a dead button looks dead. */
function drawButton(command, seconds, info) {
    const [canvas, ctx] = newCanvas(144, 144);
    // Track keys skip tracks only in Apple Music; for anything else they skip 10 s.
    const app = String((info && info.appId) || "").toLowerCase();
    const music = app.startsWith("com.apple.") && app.includes("music");
    if (!music && command === "next") { command = "skip_forward"; seconds = 10; }
    if (!music && command === "previous") { command = "skip_backward"; seconds = 10; }
    ctx.globalAlpha = statusMessage(info) ? 0.4 : 1;
    switch (command) {
        case "skip_forward":
            drawSkip(ctx, true, seconds);
            break;
        case "skip_backward":
            drawSkip(ctx, false, seconds);
            break;
        case "next":
            drawTrackSkip(ctx, true);
            break;
        case "previous":
            drawTrackSkip(ctx, false);
            break;
        case "play_pause":
            if (info.state === "playing") drawPauseGlyph(ctx, 72, 72, 64);
            else drawPlay(ctx);
            break;
        default:
            break;
    }
    return canvas.toDataURL("image/png");
}

// Shuffle and repeat picker ----------------------------------------------------

const PICK_ACCENT = "#ff375f"; // Apple Music's pink

/** Shuffle (two crossing arrows) or repeat (a loop; a small 1 for repeat one). */
function pickGlyph(ctx, kind, x, y, s, color, one) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(1.6, s * 0.12);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const head = (hx, hy, dx) => {
        ctx.beginPath();
        ctx.moveTo(hx, hy);
        ctx.lineTo(hx - dx * s * 0.2, hy - s * 0.16);
        ctx.lineTo(hx - dx * s * 0.2, hy + s * 0.16);
        ctx.closePath();
        ctx.fill();
    };
    if (kind === "shuffle") {
        ctx.beginPath();
        ctx.moveTo(x, y + s * 0.22);
        ctx.bezierCurveTo(x + s * 0.45, y + s * 0.22, x + s * 0.45, y + s * 0.78, x + s * 0.85, y + s * 0.78);
        ctx.moveTo(x, y + s * 0.78);
        ctx.bezierCurveTo(x + s * 0.45, y + s * 0.78, x + s * 0.45, y + s * 0.22, x + s * 0.85, y + s * 0.22);
        ctx.stroke();
        head(x + s, y + s * 0.22, 1);
        head(x + s, y + s * 0.78, 1);
    } else if (kind === "autoplay") {
        // Infinity, as Apple Music's AutoPlay button.
        ctx.beginPath();
        const cx = x + s * 0.5, cy = y + s * 0.5, a = s * 0.46, b = s * 0.22;
        for (let t = 0; t <= Math.PI * 2 + 0.01; t += 0.1) {
            const d = 1 + Math.sin(t) * Math.sin(t);
            const px = cx + (a * Math.cos(t)) / d, py = cy + (b * 2 * Math.sin(t) * Math.cos(t)) / d;
            if (t === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.stroke();
    } else {
        ctx.beginPath();
        ctx.moveTo(x + s * 0.1, y + s * 0.62);
        ctx.lineTo(x + s * 0.1, y + s * 0.42);
        ctx.quadraticCurveTo(x + s * 0.1, y + s * 0.22, x + s * 0.3, y + s * 0.22);
        ctx.lineTo(x + s * 0.82, y + s * 0.22);
        ctx.moveTo(x + s * 0.9, y + s * 0.38);
        ctx.lineTo(x + s * 0.9, y + s * 0.58);
        ctx.quadraticCurveTo(x + s * 0.9, y + s * 0.78, x + s * 0.7, y + s * 0.78);
        ctx.lineTo(x + s * 0.18, y + s * 0.78);
        ctx.stroke();
        head(x + s * 0.98, y + s * 0.22, 1);
        head(x + s * 0.02, y + s * 0.78, -1);
        if (one) {
            ctx.font = `bold ${Math.round(s * 0.42)}px ${FONT}`;
            ctx.textAlign = "center";
            ctx.fillText("1", x + s * 0.5, y + s * 0.65);
        }
    }
    ctx.restore();
}

/**
 * Long touch: Shuffle and Repeat, the picked one ringed; each shows its state now (ON / OFF,
 * OFF / ALL / ONE). Turn to pick, tap or press to change it.
 * model: { title, rows: [{ kind: "shuffle" | "repeat" | "autoplay", name, value, on, picked, available,
 *   statusOnly }], message } (AutoPlay is shown only: the Apple TV takes no command for it)
 */
export function renderPicker(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textBaseline = "alphabetic";
    drawText(ctx, model.title || "Now Playing", 8, 13, 184, `600 11px ${FONT}`, "#d0d0d0");
    if (model.message) {
        ctx.textAlign = "center";
        drawText(ctx, model.message, 100, 56, 188, `bold 13px ${FONT}`, "#9e9e9e");
        ctx.textAlign = "left";
        return canvas.toDataURL("image/png");
    }
    const h = 30;
    // Two rows show at once: the list scrolls so the picked one is in view.
    const picked = Math.max(0, model.rows.findIndex((r) => r.picked));
    const first = Math.min(Math.max(0, picked - 1), Math.max(0, model.rows.length - 2));
    model.rows.forEach((r, i) => {
        if (i < first || i > first + 1) return;
        const y = 20 + (i - first) * (h + 2);
        roundedPath(ctx, 6, y, 188, h - 2, 8);
        ctx.fillStyle = r.picked ? "rgba(255,55,95,0.22)" : "rgba(255,255,255,0.07)";
        ctx.fill();
        if (r.picked) {
            ctx.lineWidth = 2;
            ctx.strokeStyle = PICK_ACCENT;
            ctx.stroke();
        }
        const color = !r.available ? "#616161" : r.on ? PICK_ACCENT : "#ffffff";
        pickGlyph(ctx, r.kind, 14, y + 5, 18, color, r.value === "ONE");
        drawText(ctx, r.name, 40, y + 19, 90, `bold 14px ${FONT}`, r.available ? "#ffffff" : "#757575");
        // The state, as a chip at the right.
        const text = r.available ? r.value : "N/A";
        ctx.font = `bold 11px ${FONT}`;
        const w = ctx.measureText(text).width + 14;
        roundedPath(ctx, 186 - w, y + 6, w, 16, 8);
        ctx.fillStyle = r.on && r.available ? PICK_ACCENT : "rgba(255,255,255,0.16)";
        ctx.fill();
        ctx.fillStyle = r.available ? "#ffffff" : "#9e9e9e";
        ctx.textAlign = "center";
        ctx.fillText(text, 186 - w / 2, y + 18);
        ctx.textAlign = "left";
    });
    // Scroll marks: more rows above or below.
    ctx.fillStyle = "rgba(255,255,255,0.5)";
    if (first > 0) drawText(ctx, "▲", 186, 13, 10, `9px ${FONT}`, "rgba(255,255,255,0.5)");
    if (first + 2 < model.rows.length) drawText(ctx, "▼", 186, 96, 10, `9px ${FONT}`, "rgba(255,255,255,0.5)");
    const pickedRow = model.rows[picked] || {};
    ctx.textAlign = "center";
    drawText(ctx, pickedRow.statusOnly ? "Status only · set it on the Apple TV" : "Turn to pick · tap to change",
        100, 96, 170, `600 10px ${FONT}`, PICK_ACCENT);
    ctx.textAlign = "left";
    return canvas.toDataURL("image/png");
}
