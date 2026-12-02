/// Bindings to TvInputCanvas.js, which draws the TV Input dial strip and keys.
module StreamDeck.Homebridge.TvInputCanvas

open Fable.Core

/// Left edge and width of the dial's chip row, in strip pixels (shared with the drawing code).
[<Import("CHIP_LEFT", "./TvInputCanvas.js")>]
let chipLeft: int = jsNative

[<Import("CHIP_WIDTH", "./TvInputCanvas.js")>]
let chipWidth: int = jsNative

/// Changes whenever the image for this model would change.
[<Import("signature", "./TvInputCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./TvInputCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./TvInputCanvas.js")>]
let renderKey(model: obj) : string = jsNative
