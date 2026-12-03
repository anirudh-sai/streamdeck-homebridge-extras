// Drawing and networking for the Now Playing action.
// Plain JavaScript (imported from NowPlaying.fs) because it is mostly canvas calls.
// Every image is drawn on a canvas and sent to Stream Deck as one PNG.

import { helperFetch } from "./HelperAuth.js";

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

/** Current state from the helper. Never rejects: problems come back as flags. */
export async function fetchNowPlaying(baseUrl) {
    const base = trimBase(baseUrl);
    if (!base) return { configured: false };

    try {
        const response = await fetchWithTimeout(base + "/nowplaying");
        if (response.status === 401) return { configured: true, reachable: false, unauthorized: true };
        if (!response.ok) return { configured: true, reachable: false };
        return { configured: true, reachable: true, ...(await response.json()) };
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
    return info.artist || info.album || "";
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
    ].join("|");
}

// Drawing helpers ---------------------------------------------------------

const FORMAT_NAMES = {
    atmos: ["Dolby Atmos", "Atmos"],
    hires: ["Hi-Res Lossless", "Hi-Res"],
    lossless: ["Lossless", "Lossless"],
};

/** Apple Music's Lossless mark (white on transparent, from Apple Music's own screen). */
const LOSSLESS_MARK_RATIO = 1.594;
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

/** Dolby's double-D: two D shapes back to back, h tall, left edge x, centred on cy. */
function dolbyGlyph(ctx, x, cy, h) {
    const r = h / 2;
    const top = cy - r;
    const stem = h * 0.12;
    // Left: flat side left, curve facing the middle. Right: mirrored.
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x + stem, top);
    ctx.arc(x + stem, cy, r, -Math.PI / 2, Math.PI / 2);
    ctx.lineTo(x, top + h);
    ctx.closePath();
    ctx.fill();
    const right = x + 2 * (stem + r) + h * 0.08;
    ctx.beginPath();
    ctx.moveTo(right, top);
    ctx.lineTo(right - stem, top);
    ctx.arc(right - stem, cy, r, -Math.PI / 2, Math.PI / 2, true);
    ctx.lineTo(right, top + h);
    ctx.closePath();
    ctx.fill();
    return right - x;
}

/** The badge's text and width: the full name, or the short one when it does not fit maxWidth. */
function formatBadgeSize(ctx, format, h, short, maxWidth) {
    const names = FORMAT_NAMES[format];
    if (!names) return null;
    const font = `600 ${Math.max(9, Math.round(h * 0.5))}px ${FONT}`;
    ctx.font = font;
    const glyphH = h * (format === "atmos" ? 0.56 : 0.7);
    const glyphW = format === "atmos" ? glyphH * 1.2 + glyphH * 0.32 : glyphH * LOSSLESS_MARK_RATIO;
    const pad = h * 0.38;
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
    const { text, font, glyphH, pad, w } = size;
    const x = left !== undefined ? left : right - w;
    ctx.save();
    // As Apple Music draws it: a capsule with a fine, soft outline on a faint dark shade.
    roundedPath(ctx, x + 0.5, y + 0.5, w - 1, h - 1, (h - 1) / 2);
    ctx.fillStyle = "rgba(0,0,0,0.32)";
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.55)";
    ctx.lineWidth = Math.max(0.75, h * 0.04);
    ctx.stroke();
    ctx.fillStyle = !text && format === "hires" ? "#ffd54f" : "#ffffff";
    ctx.globalAlpha = 0.92;
    const cy = y + h / 2;
    const gw = format === "atmos" ? dolbyGlyph(ctx, x + pad, cy, glyphH) : waveGlyph(ctx, x + pad, cy, glyphH);
    ctx.font = font;
    ctx.textBaseline = "middle";
    ctx.textAlign = "left";
    if (text) ctx.fillText(text, x + pad + gw + h * 0.22, cy + 0.5);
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

/** "🔊 48%", "Muted", "Update helper", or "" when the helper has no volume (no LG TV on). */
function volumeText(info) {
    if (info.muted) return "Muted";
    if (typeof info.volume === "number") return `🔊 ${Math.round(info.volume)}%`;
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
const SCROLL_SPEED = 32; // pixels per second
const SCROLL_GAP = 36; // space between the end of the title and its repeat
const SCROLL_FRAME_MS = 50;

/** Dial strip, with the title shifted left by titleOffset pixels (0 = static, ellipsised). */
function drawDial(info, art, icon, titleOffset) {
    const [canvas, ctx] = newCanvas(200, 100);

    const message = statusMessage(info);
    if (message) {
        if (info.app) drawAppIcon(ctx, icon, 10, 26, 48, info.app);
        const x = info.app ? 70 : 12;
        drawText(ctx, info.app || "Apple TV", x, 45, 200 - x - 8, `bold 15px ${FONT}`, "#ffffff");
        drawText(ctx, message, x, 65, 200 - x - 8, `13px ${FONT}`, "#9e9e9e");
        return canvas.toDataURL("image/png");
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
    if (titleOffset > 0) {
        // Mid-scroll: the full title and its repeat, clipped to the text column.
        ctx.save();
        ctx.beginPath();
        ctx.rect(TITLE_X, 0, TITLE_W + 4, 30);
        ctx.clip();
        ctx.font = TITLE_FONT;
        ctx.fillStyle = "#ffffff";
        const repeatAt = ctx.measureText(info.title).width + SCROLL_GAP;
        withShadow(ctx, () => {
            ctx.fillText(info.title, TITLE_X - titleOffset, 21);
            ctx.fillText(info.title, TITLE_X - titleOffset + repeatAt, 21);
        });
        ctx.restore();
    } else {
        drawText(ctx, info.title, TITLE_X, 21, TITLE_W, TITLE_FONT, "#ffffff");
    }
    const second = details(info);
    if (second) drawText(ctx, second, TITLE_X, 42, TITLE_W, `13px ${FONT}`, "#e6e6e6");
    // App name, with the TV volume at the right end of the same line.
    const appY = second ? 64 : 42;
    const volume = volumeText(info);
    let volumeWidth = 0;
    if (volume) {
        const volumeFont = `bold 12px ${FONT}`;
        ctx.font = volumeFont;
        volumeWidth = Math.min(ctx.measureText(volume).width, TITLE_W - 30) + 8;
        ctx.textAlign = "right";
        drawText(ctx, volume, 194, appY, TITLE_W - 30, volumeFont, info.muted ? "#ff8a80" : typeof info.volume === "number" ? "#ffffff" : "#9e9e9e");
        ctx.textAlign = "left";
    }
    // The playing format (Lossless, Dolby Atmos) right after the app name.
    // The app name keeps its full width; the badge takes what is left, down to its glyph.
    ctx.font = `12px ${FONT}`;
    const appFull = ctx.measureText(info.app || "").width;
    const badgeRoom = TITLE_W - volumeWidth - appFull - 5;
    const badgeWidth = formatBadgeWidth(ctx, info.audioFormat, 14, true, Math.max(badgeRoom, 0));
    const appRoom = TITLE_W - volumeWidth - (badgeWidth ? badgeWidth + 5 : 0);
    ctx.font = `12px ${FONT}`;
    const appWidth = Math.min(ctx.measureText(info.app || "").width, appRoom);
    drawText(ctx, info.app || "", TITLE_X, appY, appRoom, `12px ${FONT}`, "#c8c8c8");
    if (badgeWidth)
        drawFormatBadge(ctx, info.audioFormat, appY - 11, 14, { left: TITLE_X + appWidth + (info.app ? 5 : 0), short: true, maxWidth: Math.max(badgeRoom, 0) });

    const p = progress(info);
    if (p != null) {
        drawBar(ctx, 6, 78, 188, 5, p);
        drawText(ctx, formatTime(info.position), 6, 96, 90, `11px ${FONT}`, "#d0d0d0");
        ctx.textAlign = "right";
        drawText(ctx, "-" + formatTime(info.total - (info.position || 0)), 194, 96, 90, `11px ${FONT}`, "#d0d0d0");
        ctx.textAlign = "left";
    }

    return canvas.toDataURL("image/png");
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

function scrollOffset(scroll) {
    const elapsed = Date.now() - scroll.started - SCROLL_HOLD_MS;
    return Math.max(0, Math.min(scroll.distance, (elapsed * SCROLL_SPEED) / 1000));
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
        const offset = scrollOffset(scroll);
        const done = offset >= scroll.distance;
        if (done) stopScroll(context);
        const [art, icon] = await loadImages(scroll.info, scroll.base);
        // Once round, the title is drawn static (ellipsised) again and stays that way.
        scroll.onFrame(drawDial(scroll.info, art, icon, done ? 0 : offset));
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
            const scroll = { info, base, started: Date.now(), distance, onFrame, busy: false, stop: () => {} };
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

/** Stops a dial's scroll and forgets its title, e.g. when the dial disappears. */
export function forgetDial(context) {
    stopScroll(context);
    lastTitles.delete(context);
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
    drawFormatBadge(ctx, info.audioFormat, 8, 20, { right: 138, maxWidth: 96 });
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

/** Image for a Now Playing key, following its display setting. */
export async function renderKeyFor(info, baseUrl, display, command, seconds) {
    if (display === "button") return drawButton(command, seconds, info);
    if (display in TILES) return renderTile(info, baseUrl, TILES[display]);
    return renderKey(info, baseUrl);
}

/** The whole 288 x 288 cover for a 2 x 2 block of keys, cut down to one key. */
async function renderTile(info, baseUrl, [sx, sy]) {
    const base = trimBase(baseUrl);
    const [art, icon] = info.reachable ? await loadImages(info, base) : [null, null];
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
        drawFormatBadge(ctx, info.audioFormat, 14, 26, { right: paused ? 236 : 278, maxWidth: paused ? 84 : 126 });

        // Title and details run across both bottom keys.
        drawText(ctx, info.title, 12, 240, 264, `bold 30px ${FONT}`, "#ffffff");
        drawText(ctx, details(info), 12, 268, 264, `22px ${FONT}`, "#d0d0d0");

        const p = progress(info);
        if (p != null) {
            ctx.fillStyle = "#3a3a3a";
            ctx.fillRect(0, 280, 288, 8);
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 280, 288 * p, 8);
        }
    }

    const [canvas, key] = newCanvas(144, 144);
    key.drawImage(big, sx, sy, 144, 144, 0, 0, 144, 144);
    return canvas.toDataURL("image/png");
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
