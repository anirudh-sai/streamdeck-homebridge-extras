module StreamDeck.Homebridge.Readout

open Fable.Core

/// How a reading compares to its comfort or safety bands. Drives the colour.
/// The six graded levels follow Dyson's air quality scale: Good, Fair, Poor,
/// Very poor, Extremely poor, Severe.
[<RequireQualifiedAccess>]
type Level =
    | Good
    | Moderate
    | Elevated
    | Bad
    | VeryBad
    | Severe
    | Neutral
    | NoData

type Reading = {
    Text: string
    Unit: string
    Level: Level
}

[<Emit("($0).toFixed($1)")>]
let private toFixed (value: float) (digits: int) : string = jsNative

[<Emit("encodeURIComponent($0)")>]
let private encodeUri(value: string) : string = jsNative

/// Colours from Dyson's scale: green, yellow, orange, red, pink, purple.
let levelColor level =
    match level with
    | Level.Good -> "#5bbe3c"
    | Level.Moderate -> "#fbdd4a"
    | Level.Elevated -> "#f2913d"
    | Level.Bad -> "#eb4c3b"
    | Level.VeryBad -> "#f37ed0"
    | Level.Severe -> "#8b5cf6"
    | Level.Neutral -> "#ffffff"
    | Level.NoData -> "#757575"

/// Dyson's name for a graded level.
let levelName level =
    match level with
    | Level.Good -> "Good"
    | Level.Moderate -> "Fair"
    | Level.Elevated -> "Poor"
    | Level.Bad -> "Very poor"
    | Level.VeryBad -> "Extremely poor"
    | Level.Severe -> "Severe"
    | Level.Neutral
    | Level.NoData -> "No data"

/// Order of the graded levels, worst highest. Neutral and NoData rank lowest.
let severity level =
    match level with
    | Level.Good -> 1
    | Level.Moderate -> 2
    | Level.Elevated -> 3
    | Level.Bad -> 4
    | Level.VeryBad -> 5
    | Level.Severe -> 6
    | Level.Neutral
    | Level.NoData -> 0

let noData = {
    Text = "--"
    Unit = ""
    Level = Level.NoData
}

let notConfigured = {
    Text = "Setup"
    Unit = ""
    Level = Level.NoData
}

let private tryNumber(value: obj option) =
    match value with
    | Some v when not(isNull v) ->
        match v with
        | :? float as f -> Some f
        | :? bool as b -> Some(if b then 1.0 else 0.0)
        | _ -> None
    | _ -> None

/// Upper limits for Good, Moderate and Elevated. Anything above the last limit is Bad.
let private bands (good: float, moderate: float, elevated: float) (value: float) =
    if value <= good then Level.Good
    elif value <= moderate then Level.Moderate
    elif value <= elevated then Level.Elevated
    else Level.Bad

/// Upper limits for Good, Fair, Poor, Very poor and Extremely poor (Dyson's scale).
/// Anything above the last limit is Severe.
let private dysonBands (good: float, fair: float, poor: float, veryPoor: float, extremelyPoor: float) (value: float) =
    if value <= good then Level.Good
    elif value <= fair then Level.Moderate
    elif value <= poor then Level.Elevated
    elif value <= veryPoor then Level.Bad
    elif value <= extremelyPoor then Level.VeryBad
    else Level.Severe

let private neutral(_: float) =
    Level.Neutral

let private number (digits: int) (unit: string) (level: float -> Level) (value: float) = {
    Text = toFixed value digits
    Unit = unit
    Level = level value
}

/// Enumerated characteristic: the value is an index into the labels.
let private enumState (labels: (string * Level) list) (value: float) =
    let index = int value

    match labels |> List.tryItem index with
    | Some(text, level) -> {
        Text = text
        Unit = ""
        Level = level
      }
    | None -> {
        Text = string index
        Unit = ""
        Level = Level.Neutral
      }

let private alarm (okText: string) (alarmText: string) =
    enumState [ okText, Level.Good; alarmText, Level.Bad ]

let private hapUnit(ch: Client.AccessoryServiceCharacteristic) =
    match ch.unit with
    | Some "celsius" -> "°C"
    | Some "percentage" -> "%"
    | Some "lux" -> "lx"
    | Some "arcdegrees" -> "°"
    | Some "seconds" -> "s"
    | Some unit -> unit
    | None -> ""

/// Turns a Homebridge characteristic into display text, unit and level.
/// PM bands follow Dyson's scale; the others are general-purpose defaults (CO2 per common indoor guidance).
let describe(ch: Client.AccessoryServiceCharacteristic) : Reading =
    match tryNumber ch.value with
    | None ->
        match ch.value with
        | Some(:? string as text) when text <> "" -> {
            Text = text
            Unit = ""
            Level = Level.Neutral
          }
        | _ -> noData
    | Some value ->
        match ch.``type`` with
        // Air quality
        | "AirQuality" ->
            value
            |> enumState [
                "Unknown", Level.NoData
                "Excellent", Level.Good
                "Good", Level.Good
                "Fair", Level.Moderate
                "Inferior", Level.Elevated
                "Poor", Level.Bad
            ]
        | "PM2_5Density" -> number 0 "µg/m³" (dysonBands(35.0, 53.0, 70.0, 150.0, 250.0)) value
        | "PM10Density" -> number 0 "µg/m³" (dysonBands(50.0, 75.0, 100.0, 350.0, 420.0)) value
        | "VOCDensity" -> number 0 "µg/m³" (bands(300.0, 1000.0, 3000.0)) value
        | "NitrogenDioxideDensity" -> number 0 "µg/m³" (bands(40.0, 100.0, 200.0)) value
        | "OzoneDensity" -> number 0 "µg/m³" (bands(100.0, 160.0, 240.0)) value
        | "SulphurDioxideDensity" -> number 0 "µg/m³" (bands(40.0, 125.0, 350.0)) value
        | "CarbonDioxideLevel"
        | "CarbonDioxidePeakLevel" -> number 0 "ppm" (bands(800.0, 1000.0, 1500.0)) value
        | "CarbonMonoxideLevel"
        | "CarbonMonoxidePeakLevel" -> number 0 "ppm" (bands(4.0, 9.0, 35.0)) value
        // Climate
        | "CurrentTemperature"
        | "TargetTemperature" -> number 1 "°C" neutral value
        | "CurrentRelativeHumidity"
        | "TargetRelativeHumidity" ->
            value
            |> number 0 "%" (fun h ->
                if h >= 30.0 && h <= 60.0 then
                    Level.Good
                else
                    Level.Moderate)
        | "CurrentAmbientLightLevel" -> number 0 "lx" neutral value
        | "AirPressure" -> number 0 "hPa" neutral value
        // Power (Eve characteristics, as exposed by Homebridge UI)
        | "Consumption"
        | "CurrentConsumption" -> number 1 "W" neutral value
        | "TotalConsumption" -> number 2 "kWh" neutral value
        | "Voltage" -> number 0 "V" neutral value
        | "ElectricCurrent" -> number 2 "A" neutral value
        // Battery
        | "BatteryLevel" ->
            value
            |> number 0 "%" (fun b ->
                if b <= 10.0 then Level.Bad
                elif b <= 20.0 then Level.Elevated
                else Level.Good)
        | "StatusLowBattery" -> alarm "OK" "Low" value
        // Binary sensors
        | "ContactSensorState" -> enumState [ "Closed", Level.Good; "Open", Level.Moderate ] value
        | "MotionDetected" -> enumState [ "Clear", Level.Neutral; "Motion", Level.Moderate ] value
        | "OccupancyDetected" -> enumState [ "Empty", Level.Neutral; "Occupied", Level.Moderate ] value
        | "LeakDetected" -> alarm "Dry" "LEAK" value
        | "SmokeDetected" -> alarm "Clear" "SMOKE" value
        | "CarbonMonoxideDetected"
        | "CarbonDioxideDetected" -> alarm "Normal" "ALERT" value
        | "StatusFault" -> alarm "OK" "Fault" value
        | "On"
        | "Active" -> enumState [ "Off", Level.Neutral; "On", Level.Good ] value
        | _ ->
            let digits = if value = floor value then 0 else 1
            number digits (hapUnit ch) neutral value

let private escapeXml(text: string) =
    text.Replace("&", "&amp;").Replace("<", "&lt;").Replace(">", "&gt;").Replace("\"", "&quot;")

let private truncate (maxLength: int) (text: string) =
    if text.Length <= maxLength then
        text
    else
        text.Substring(0, maxLength - 1) + "…"

let private valueFontSize(text: string) =
    match text.Length with
    | n when n <= 3 -> 54
    | n when n <= 5 -> 44
    | n when n <= 7 -> 34
    | _ -> 26

/// Renders a 144x144 key image as an SVG data URL: label on top, coloured value, unit below,
/// and a coloured bar at the bottom when the value has a band. Stale data is shown grey.
let renderKey (label: string) (reading: Reading) (stale: bool) =
    let color =
        if stale then
            levelColor Level.NoData
        else
            levelColor reading.Level

    let footer = if stale then "no data" else reading.Unit
    let value = truncate 10 reading.Text
    let fontSize = valueFontSize value
    let baseline = 78 + fontSize * 36 / 100
    let font = "font-family=\"Arial,Helvetica,sans-serif\" text-anchor=\"middle\""

    let bar =
        match reading.Level with
        | _ when stale -> ""
        | Level.Neutral
        | Level.NoData -> ""
        | _ -> $"<rect x=\"0\" y=\"134\" width=\"144\" height=\"10\" fill=\"{color}\"/>"

    let svg =
        String.concat "" [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"144\" height=\"144\" viewBox=\"0 0 144 144\">"
            "<rect width=\"144\" height=\"144\" fill=\"#000000\"/>"
            bar
            $"<text x=\"72\" y=\"32\" {font} font-size=\"20\" fill=\"#bdbdbd\">{escapeXml(truncate 12 label)}</text>"
            $"<text x=\"72\" y=\"{baseline}\" {font} font-size=\"{fontSize}\" font-weight=\"bold\" fill=\"{color}\">{escapeXml value}</text>"
            $"<text x=\"72\" y=\"122\" {font} font-size=\"20\" fill=\"#bdbdbd\">{escapeXml footer}</text>"
            "</svg>"
        ]

    "data:image/svg+xml;charset=utf8," + encodeUri svg

/// Payload for the $A1 touch-strip layout (title, icon, value) on Stream Deck+.
let feedback (label: string) (reading: Reading) (stale: bool) : obj =
    let text =
        if stale then "no data"
        elif reading.Unit = "" then reading.Text
        else $"{reading.Text} {reading.Unit}"

    let color =
        if stale then
            levelColor Level.NoData
        else
            levelColor reading.Level

    box {|
        title = label
        value = {| value = text; color = color |}
    |}

[<Import("renderAirQuality", "./AirQualityCanvas.js")>]
let private renderAirQuality(strip: obj, context: string, onFrame: string -> unit) : string = jsNative

/// Stops an Air Quality dial's text scroll, e.g. when the dial disappears.
[<Import("forgetAirQuality", "./AirQualityCanvas.js")>]
let forgetAirQuality(context: string) : unit = jsNative

/// Custom touch-strip layout that shows the air quality rating, PM2.5 and PM10 together.
[<Literal>]
let AirQualityLayout = "layouts/airquality.json"

/// Payload for the air quality layout: one image with a dot and rating, then PM2.5 and PM10,
/// coloured on Dyson's scale. The rating is the sensor's own (Excellent, Good, Fair...),
/// unless PM2.5 or PM10 is worse than it: then it is the worse PM level, named as Dyson does.
/// Missing readings show "--"; stale data is all grey.
/// Text that does not fit scrolls through once: those frames go to onFrame.
let airQualityFeedback
    (context: string)
    (onFrame: string -> unit)
    (label: string)
    (quality: Reading)
    (pm25: Reading)
    (pm10: Reading)
    (stale: bool)
    : obj =
    let grey = levelColor Level.NoData

    let value(reading: Reading) =
        if stale || reading.Level = Level.NoData then
            "--", grey
        else
            reading.Text, levelColor reading.Level

    let worstPm = [ pm25.Level; pm10.Level ] |> List.maxBy severity

    // The sensor's rating wins unless a PM level is worse (Excellent and Good both rank as Good).
    let sensorRated = severity quality.Level > 0

    let rating, ratingColor =
        if stale then
            "No data", grey
        elif sensorRated && severity quality.Level >= severity worstPm then
            quality.Text, levelColor quality.Level
        elif severity worstPm > 0 then
            levelName worstPm, levelColor worstPm
        elif quality.Level = Level.NoData then
            "No data", grey
        else
            quality.Text, levelColor quality.Level

    let pm25Text, pm25Color = value pm25
    let pm10Text, pm10Color = value pm10

    box {|
        canvas =
            renderAirQuality(
                box {|
                    title = label
                    rating = rating
                    ratingColor = ratingColor
                    pm25 = pm25Text
                    pm25Color = pm25Color
                    pm10 = pm10Text
                    pm10Color = pm10Color
                    unit = "µg/m³"
                |},
                context,
                onFrame
            )
    |}
