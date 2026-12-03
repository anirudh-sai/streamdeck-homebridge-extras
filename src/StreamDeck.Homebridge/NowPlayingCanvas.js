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

/**
 * Apple Music's Lossless mark: a ribbon of three looping wave strands, tall on the left and
 * trailing off to the right. h tall, left edge x, centred on cy. Returns its width.
 */
function waveGlyph(ctx, x, cy, h) {
    const w = h * 1.45;
    ctx.save();
    ctx.strokeStyle = ctx.fillStyle;
    ctx.lineWidth = Math.max(0.8, h * 0.055);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (let k = 0; k < 3; k++) {
        ctx.beginPath();
        const steps = 40;
        for (let i = 0; i <= steps; i++) {
            const t = i / steps;
            const amp = h * 0.36 * (1 - 0.45 * t);
            const y = cy - amp * Math.sin(Math.PI * 2 * 1.5 * t + Math.PI / 2 + 0.45 * k) + (k - 1) * h * 0.15;
            const px = x + w * t + k * h * 0.1;
            if (i === 0) ctx.moveTo(px, y);
            else ctx.lineTo(px, y);
        }
        ctx.stroke();
    }
    ctx.restore();
    return w + 2 * h * 0.1;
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
    const font = `bold ${Math.max(9, Math.round(h * 0.5))}px ${FONT}`;
    ctx.font = font;
    const glyphH = h * 0.56;
    const glyphW = format === "atmos" ? glyphH * 1.2 + glyphH * 0.32 : glyphH * 1.65;
    const pad = h * 0.28;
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
    roundedPath(ctx, x, y, w, h, h * 0.28);
    // As Apple Music draws it: a white outline (on a light shade, to stay legible on artwork).
    ctx.fillStyle = "rgba(0,0,0,0.45)";
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.95)";
    ctx.lineWidth = Math.max(1, h * 0.07);
    ctx.stroke();
    ctx.fillStyle = !text && format === "hires" ? "#ffd54f" : "#ffffff";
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
