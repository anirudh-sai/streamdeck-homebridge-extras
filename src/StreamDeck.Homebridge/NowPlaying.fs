/// Bindings to NowPlayingCanvas.js, which talks to the Now Playing helper on the
/// Homebridge Mac and draws the dial strip and key images.
module StreamDeck.Homebridge.NowPlaying

open Fable.Core

/// State from the helper. Never fails; problems come back as flags inside the object.
[<Import("fetchNowPlaying", "./NowPlayingCanvas.js")>]
let fetchInfo(baseUrl: string) : JS.Promise<obj> = jsNative

/// Changes whenever the image for this state would change.
[<Import("signature", "./NowPlayingCanvas.js")>]
let signature(info: obj, width: int) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip. When a new title is too
/// long to fit, it scrolls through once: those frames are passed to onFrame.
/// The Shuffle / Repeat picker on the dial strip (a long touch).
[<Import("renderPicker", "./NowPlayingCanvas.js")>]
let renderPicker(model: obj) : string = jsNative

[<Import("renderDial", "./NowPlayingCanvas.js")>]
let renderDial(info: obj, baseUrl: string, context: string, onFrame: string -> unit) : JS.Promise<string> = jsNative

/// Stops a dial's title scroll and forgets its title.
/// Timing of scrolls that just ended, for the log ("" when none).
[<Import("takeScrollStats", "./NowPlayingCanvas.js")>]
let takeScrollStats() : string = jsNative

/// A title is moving on this dial or cover key (its frames come from the scroll alone).
[<Import("isScrolling", "./NowPlayingCanvas.js")>]
let isScrolling(context: string) : bool = jsNative

[<Import("forgetDial", "./NowPlayingCanvas.js")>]
let forgetDial(context: string) : unit = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./NowPlayingCanvas.js")>]
let renderKey(info: obj, baseUrl: string) : JS.Promise<string> = jsNative

/// Signature for a key, taking its display setting into account.
[<Import("keySignature", "./NowPlayingCanvas.js")>]
let keySignature(info: obj, display: string, command: string, seconds: int) : string = jsNative

/// 144 x 144 PNG data URL for a key: whole cover, a quarter of a 2 x 2 cover, or a button.
[<Import("renderKeyFor", "./NowPlayingCanvas.js")>]
/// context and onFrame: a cover key's title scroll frames (a long title scrolls through once).
let renderKeyFor
    (
        info: obj,
        baseUrl: string,
        display: string,
        command: string,
        seconds: int,
        context: string,
        onFrame: string -> unit
    ) : JS.Promise<string> =
    jsNative

/// Fire-and-forget remote command: play_pause, next, previous, volume_up, volume_down.
[<Import("sendCommand", "./NowPlayingCanvas.js")>]
let sendCommand(baseUrl: string, name: string) : unit = jsNative
