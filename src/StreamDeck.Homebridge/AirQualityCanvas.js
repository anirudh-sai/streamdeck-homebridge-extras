// Draws the Air Quality dial strip (200 x 100) as one image.
// Layout text items cannot have outlines or shadows, so the strip is drawn on a canvas:
// every piece of text gets a dark outline and halo, so it reads on any strip background.
//
// Text that does not fit is first shrunk a little. If it still does not fit, it scrolls
// through once, like the Now Playing title, then stays put, cut short with "…". A scroll
// starts again when the rating changes or a value starts to overflow.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";

const SCROLL_HOLD_MS = 1200; // text sits still this long before scrolling
const SCROLL_SPEED = 32; // pixels per second
const SCROLL_GAP = 36; // space between the end of the text and its repeat
const SCROLL_FRAME_MS = 50;

/** Draws text with a dark outline and soft shadow, then the fill on top. */
function legibleText(ctx, text, x, y, font, color) {
    ctx.font = font;
    ctx.lineJoin = "round";
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.55)";
    ctx.shadowBlur = 3;
    ctx.lineWidth = 2;
    ctx.strokeStyle = "rgba(0,0,0,0.35)";
    ctx.strokeText(text, x, y);
    ctx.restore();
    ctx.fillStyle = color;
    ctx.fillText(text, x, y);
}

function ellipsis(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) return text;
    let t = text;
    while (t.length > 1 && ctx.measureText(t + "…").width > maxWidth) t = t.slice(0, -1);
    return t + "…";
}

function measure(font, text) {
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = font;
    return ctx.measureText(text).width;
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

// Layout ---------------------------------------------------------------------

const COLUMNS = [
    { x: 10, width: 88 },
    { x: 104, width: 90 },
];

/** Value size range: shrink from 30 px to 24 px before scrolling. The unit is half the value size. */
const VALUE_MAX = 30;
const VALUE_MIN = 24;

/** Where each piece goes, at what size, and how far it must scroll (0 = it fits). */
function plan(s) {
    const titleFont = `500 11px ${FONT}`;
    const titleWidth = Math.min(80, measure(titleFont, s.title || ""));
    const ratingX = 29;
    const ratingWidth = 192 - titleWidth - 8 - ratingX;

    let ratingSize = 19;
    while (ratingSize > 14 && measure(`bold ${ratingSize}px ${FONT}`, s.rating) > ratingWidth) ratingSize--;
    const ratingFont = `bold ${ratingSize}px ${FONT}`;
    const ratingText = measure(ratingFont, s.rating);

    const values = [
        { label: "PM2.5", value: s.pm25, color: s.pm25Color },
        { label: "PM10", value: s.pm10, color: s.pm10Color },
    ].map((v, i) => {
        const column = COLUMNS[i];
        const unit = v.value === "--" ? "" : s.unit || "";
        const width = (size) =>
            measure(`bold ${size}px ${FONT}`, v.value) + (unit ? 4 + measure(`600 ${Math.round(size / 2)}px ${FONT}`, unit) : 0);
        let size = VALUE_MAX;
        while (size > VALUE_MIN && width(size) > column.width) size--;
        const total = width(size);
        return {
            ...v,
            ...column,
            unit,
            size,
            total,
            distance: total > column.width ? total + SCROLL_GAP : 0,
        };
    });

    return {
        title: s.title || "",
        titleFont,
        rating: {
            x: ratingX,
            width: ratingWidth,
            font: ratingFont,
            total: ratingText,
            distance: ratingText > ratingWidth ? ratingText + SCROLL_GAP : 0,
        },
        values,
    };
}

/** What has to scroll. A new scroll starts when this changes. */
function scrollKey(s, p) {
    return JSON.stringify([s.rating, p.rating.distance > 0, p.values.map((v) => v.distance > 0)]);
}

function maxDistance(p) {
    return Math.max(p.rating.distance, ...p.values.map((v) => v.distance));
}

// Drawing ----------------------------------------------------------------------

/**
 * Draws a piece that may not fit: scrolled by offset while scrolling, or cut short with "…"
 * once it has scrolled through (offset null). draw(x) draws it with its left edge at x.
 */
function drawClipped(ctx, x, y, width, height, distance, offset, draw, drawStatic) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(x - 2, y, width + 4, height);
    ctx.clip();
    if (distance > 0 && offset != null) {
        draw(x - offset);
        draw(x - offset + distance);
    } else if (distance > 0) {
        drawStatic(x);
    } else {
        draw(x);
    }
    ctx.restore();
}

/** offset: pixels scrolled so far, or null when not scrolling (overflowing text gets "…"). */
function draw(s, p, offset) {
    const canvas = document.createElement("canvas");
    canvas.width = 200;
    canvas.height = 100;
    const ctx = canvas.getContext("2d");

    // Sensor name, top right.
    ctx.font = p.titleFont;
    const title = ellipsis(ctx, p.title, 80);
    ctx.textAlign = "right";
    legibleText(ctx, title, 192, 23, p.titleFont, "#d0d0d0");
    ctx.textAlign = "left";

    // Dot in the rating colour, with a dark ring so it shows on any background.
    ctx.beginPath();
    ctx.arc(17, 19, 6.5, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(17, 19, 5.5, 0, Math.PI * 2);
    ctx.fillStyle = s.ratingColor;
    ctx.fill();

    // Rating in white, beside the dot, never running into the name.
    const r = p.rating;
    drawClipped(
        ctx,
        r.x,
        4,
        r.width,
        30,
        r.distance,
        offset == null ? null : Math.min(offset, r.distance),
        (x) => legibleText(ctx, s.rating, x, 26, r.font, "#ffffff"),
        (x) => {
            ctx.font = r.font;
            legibleText(ctx, ellipsis(ctx, s.rating, r.width), x, 26, r.font, "#ffffff");
        },
    );

    // PM columns: label, then the value (coloured) with its unit right after it.
    for (const v of p.values) {
        legibleText(ctx, v.label, v.x, 55, `600 16px ${FONT}`, "#ececec");
        const valueFont = `bold ${v.size}px ${FONT}`;
        const unitFont = `600 ${Math.round(v.size / 2)}px ${FONT}`;
        const drawValue = (x) => {
            legibleText(ctx, v.value, x, 90, valueFont, v.color);
            if (v.unit) legibleText(ctx, v.unit, x + measure(valueFont, v.value) + 4, 90, unitFont, "#dcdcdc");
        };
        drawClipped(
            ctx,
            v.x,
            60,
            v.width,
            40,
            v.distance,
            offset == null ? null : Math.min(offset, v.distance),
            drawValue,
            // After scrolling: the value in full, the unit cut short if it has to be.
            (x) => {
                legibleText(ctx, v.value, x, 90, valueFont, v.color);
                if (v.unit) {
                    ctx.font = unitFont;
                    const left = v.width - measure(valueFont, v.value) - 4;
                    if (left > 10) legibleText(ctx, ellipsis(ctx, v.unit, left), x + measure(valueFont, v.value) + 4, 90, unitFont, "#dcdcdc");
                }
            },
        );
    }

    return canvas.toDataURL("image/png");
}

// Scrolling, per dial -----------------------------------------------------------

const lastKeys = new Map(); // context -> scrollKey of what was last shown
const scrolls = new Map(); // context -> { s, started, distance, onFrame, stop }

function scrollOffset(scroll) {
    const elapsed = Date.now() - scroll.started - SCROLL_HOLD_MS;
    return Math.max(0, (elapsed * SCROLL_SPEED) / 1000);
}

function stopScroll(context) {
    const scroll = scrolls.get(context);
    if (scroll) {
        scroll.stop();
        scrolls.delete(context);
    }
}

function scrollTick(context) {
    const scroll = scrolls.get(context);
    if (!scroll) return;
    const p = plan(scroll.s);
    const offset = scrollOffset(scroll);
    if (offset >= maxDistance(p)) {
        // Once round: back to still text, cut short with "…" where it has to be.
        stopScroll(context);
        scroll.onFrame(draw(scroll.s, p, null));
    } else {
        scroll.onFrame(draw(scroll.s, p, offset));
    }
}

/**
 * Air Quality strip as a PNG data URL.
 * s: { title, rating, ratingColor, pm25, pm25Color, pm10, pm10Color, unit }
 * Values are display text ("12" or "--"); an empty unit is not drawn.
 * When text has to scroll, later frames go to onFrame (for this dial's context).
 */
export function renderAirQuality(s, context, onFrame) {
    const p = plan(s);
    const key = scrollKey(s, p);

    if (key !== lastKeys.get(context)) {
        lastKeys.set(context, key);
        stopScroll(context);
        if (maxDistance(p) > 0 && onFrame) {
            const scroll = { s, started: Date.now(), onFrame, stop: () => {} };
            scroll.stop = workerTicker(SCROLL_FRAME_MS, () => scrollTick(context));
            scrolls.set(context, scroll);
        }
    }

    const scroll = scrolls.get(context);
    if (scroll) {
        scroll.s = s; // keep values current while scrolling
        return draw(s, p, scrollOffset(scroll));
    }
    return draw(s, p, null);
}

/** Stops a dial's scroll and forgets what it showed, e.g. when the dial disappears. */
export function forgetAirQuality(context) {
    stopScroll(context);
    lastKeys.delete(context);
}
