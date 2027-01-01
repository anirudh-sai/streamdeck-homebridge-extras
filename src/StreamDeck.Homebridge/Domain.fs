module StreamDeck.Homebridge.Domain

open Fable.SimpleJson

type GlobalSettings = {
    Host: string
    UserName: string
    Password: string
    UpdateInterval: int
    /// The helper on the Homebridge Mac (tools/nowplaying-helper), shared by every action:
    /// base URL (e.g. http://mac.local:8765) and its Basic auth login, if it has one.
    HelperUrl: string option
    HelperUser: string option
    HelperPassword: string option
    /// Scene Status: the scene setup, shared by every Scene Status action and the Sensors
    /// scene panel. None: not set up (or only in an action's own settings, from 1.26.0.0).
    Scene: SceneConfig option
    /// Smart Panel: the setups of the actions it borrows (Now Playing, TV Status, Purifier,
    /// AC, Sensors, Air Quality, the Inverter / Power Circuit totals), saved by the plugin as
    /// JSON: { "kind:Controller": { action, settings } }.
    SmartSources: string option
    /// Smart Panel: where each thing first showed, per layout (JSON: "layout|d|kind" → slot).
    SmartOrder: string option
    /// The mains supply: its state and since when, and the last outage (JSON).
    Supply: string option
}

and ActionSetting = {
    AccessoryId: string option
    CharacteristicType: string option
    TargetValue: float option
    Speed: int option
    /// Readout only: text shown above the value. Defaults to the accessory name.
    Label: string option
    /// Now Playing only: base URL of the helper on the Homebridge Mac, e.g. http://mac.local:8765
    HelperUrl: string option
    /// Now Playing and Energy: the helper's Basic auth login. None: the helper has no login.
    HelperUser: string option
    HelperPassword: string option
    /// TV Input only: identifiers of the inputs to show. None means all of the TV's inputs.
    InputIds: int[] option
    /// TV Input key only: the input the key switches to. None means "next input".
    InputId: int option
    /// Now Playing key only: what a press does. play_pause (default), next, previous,
    /// skip_forward, skip_backward or none.
    KeyCommand: string option
    /// Now Playing key only: artwork (default, whole cover), tl / tr / bl / br (one
    /// quarter of a cover spread over a 2 x 2 block of keys) or button (the press's icon).
    KeyDisplay: string option
    /// Now Playing key only: seconds for skip_forward / skip_backward. Default 10.
    SkipSeconds: int option
    /// AC key only: power (default), temp_up, temp_down, fan, swing, jet, light, or
    /// switch:<uniqueId> for one of the AC's mode switches (LG: Cool, Dry, Fan, Diet).
    /// Purifier key only: power (default), fan, fan_up, fan_down, auto, night, monitoring, info.
    AcKey: string option
    /// AC only: the smart plug or switch that powers the AC (e.g. "AC Main"). When set and
    /// off, the controls are greyed out and a press turns it on. None: no main switch.
    MainSwitchId: string option
    /// Energy only: the readings to show, from W, V, A and kWh, in that order. None: all.
    EnergyReadings: string[] option
    /// Energy meter only: shown on a Smart Panel key while it draws more than this (W).
    SmartAbove: float option
    /// Energy only: the helper's id of the plug (tapo:..., tuya:..., wiz:..., hap:...).
    /// None: the Homebridge accessory in AccessoryId (settings from before 1.15).
    PowerDevice: string option
    /// Energy only: the plug's name when it was picked, shown until the helper answers.
    PowerDeviceName: string option
    /// TV Input only: the TV's inputs in the order to show them (and step through).
    /// None: the TV's own order.
    InputOrder: int[] option
    /// TV Input only: names to show instead of the TV's.
    InputNames: InputName[] option
    /// Energy Total only: the plugs to add up (helper ids, with their names when picked).
    PowerDeviceList: PlugRef[] option
    /// Sensors only: the temperature / humidity and door sensors to show (helper ids, with
    /// their names when picked).
    SensorList: PlugRef[] option
    /// Sensors only: names to show instead of the sensors' own (by helper id).
    SensorNames: PlugRef[] option
    /// TV Status only: the helper's id of the TV (lgtv:<mac>). None: the helper's first TV.
    StatusTv: string option
    /// TV Status only: the Homebridge fan (RotationSpeed) that is the TV's volume, as for Now Playing.
    StatusVolumeId: string option
    /// TV Status only: names to show for the TV's inputs (by input id, e.g. HDMI_2).
    StatusInputNames: PlugRef[] option
    /// TV Status only: the TV's inputs in the order to show them (by input id). None: the TV's order.
    StatusInputOrder: string[] option
    /// TV Status only: inputs left out of the Inputs page (by input id).
    StatusInputsHidden: string[] option
    /// Now Playing dial only: volume presses per dial detent (1-5). None: 1.
    VolumeStep: int option
    /// Now Playing dial only: press and turn skips to the next / previous track.
    PressTurnSkip: bool option
    /// Scene Status only: the scene switches and the switches the scene logic runs on.
    Scene: SceneConfig option
    /// What this one button shows and does. None or "dynamic": the action's usual behaviour
    /// (paging, switching by itself). Scene Controller: scene:<switch id>, movie, bedroom or
    /// reset. Sensors: main, motion or scene. TV Status dial: a page (status, inputs,
    /// brightness, volume, info). Air Purifier dial: page:0 (main), page:1 (air), page:2 (filter).
    Control: string option
    /// Smart Panel only: its slot (1 to 12). Slot 1 shows the most important thing.
    Slot: int option
    /// TV Status only: the TV input the Apple TV is on (e.g. HDMI_2); its current app is shown
    /// instead of the input's name. None: the input named "Apple TV"; "none": never.
    StatusAtvInput: string option
    /// Washer only: the washer plugin's status URL. None: the Homebridge host on port 8582.
    WasherUrl: string option
}

/// Energy Total: one plug in the list, by the helper's id, with its name when it was picked.
and PlugRef = { Id: string; Name: string }

/// TV Input: a name the user gave one of the TV's inputs.
and InputName = { Id: int; Name: string }

/// Scene Status: one scene, by the stateful switch that is on while it is the active scene.
/// Name: shown while the power is on (blank: the switch's name). SaverName: shown during a
/// power cut (blank: Name).
and SceneEntry = {
    Id: string
    Name: string option
    SaverName: string option
}

/// Scene Status: the switches the scene logic runs on. Every one is optional.
and SceneConfig = {
    Scenes: SceneEntry[]
    /// Movie Mode: when on, its name replaces the scene's.
    Movie: SceneEntry option
    /// On once the scene has been set and checked (e.g. IsSceneSet).
    SetId: string option
    /// The lock held while a scene is being set; it stays on when setting failed (e.g. IsExecuting).
    ExecutingId: string option
    /// The momentary switch that runs the scene logic (e.g. TriggerSceneAutomation).
    TriggerId: string option
    /// Mains power (on) or a power cut (off).
    SupplyId: string option
    /// On while the bedroom lights are off.
    BedroomOffId: string option
    /// On while sleep mode is on (e.g. IsSleepOn).
    SleepId: string option
    /// On while a wake-up (alarm) is set (e.g. IsWakeUpSet).
    WakeId: string option
    /// Auto On: a lock (or switch); locked (on) while the home turns things back on by itself
    /// and its sensor automations run, unlocked (off) while that is disabled.
    AutoOnId: string option
    /// On in the day (e.g. IsDay).
    DayId: string option
    /// On at night (e.g. IsNight).
    NightId: string option
    /// On while working from home.
    WfhId: string option
    /// Monitor priority: on while the lights behind the monitor turn off by themselves.
    MonitorId: string option
    /// Table light: the helper's Tapo light set to each scene's saved look when that scene is set.
    TableLightId: string option
    /// Table light: accessories that must be on (or detecting) for the look to be set.
    TableNeedOn: string[] option
    /// Table light: accessories that must be off.
    TableNeedOff: string[] option
    /// Someone home (a switch or occupancy sensor): off, every key and strip goes black.
    SomeoneHomeId: string option
    /// The table light in Homebridge: off while Sleep is on, every key and strip goes black.
    TableLightHbId: string option
    /// Blackout switch (e.g. the room's "off" state): on, every key and strip goes black.
    BlackoutId: string option
    /// Album colours on the table light (the helper): off while this switch is off; none: on.
    AlbumLightId: string option
    /// Reset with Sleep on: the delay switch turned on first (e.g. Delay1Min).
    DelayId: string option
    /// Outage watch (temporary): off stops the plugin switching Power from the plugs; none: on.
    OutageWatchId: string option
    /// Bathroom freshener: the bathroom light, and the helper's door and humidity sensors (their
    /// ids). It sprays only with a light and a door picked.
    FreshLightId: string option
    FreshDoorId: string option
    FreshHumidityId: string option
    /// On for a while after a shower (e.g. RecentShower): one spray once the bathroom is empty.
    FreshShowerId: string option
}

let emptyActionSetting = {
    AccessoryId = None
    CharacteristicType = None
    TargetValue = None
    Speed = None
    Label = None
    HelperUrl = None
    HelperUser = None
    HelperPassword = None
    InputIds = None
    InputId = None
    KeyCommand = None
    KeyDisplay = None
    SkipSeconds = None
    AcKey = None
    MainSwitchId = None
    EnergyReadings = None
    SmartAbove = None
    PowerDevice = None
    PowerDeviceName = None
    InputOrder = None
    InputNames = None
    PowerDeviceList = None
    SensorList = None
    SensorNames = None
    StatusTv = None
    StatusVolumeId = None
    StatusInputNames = None
    StatusInputOrder = None
    StatusInputsHidden = None
    VolumeStep = None
    PressTurnSkip = None
    Scene = None
    Control = None
    Slot = None
    StatusAtvInput = None
    WasherUrl = None
}

let emptySceneConfig = {
    Scenes = [||]
    Movie = None
    SetId = None
    ExecutingId = None
    TriggerId = None
    SupplyId = None
    BedroomOffId = None
    SleepId = None
    WakeId = None
    AutoOnId = None
    DayId = None
    NightId = None
    WfhId = None
    MonitorId = None
    TableLightId = None
    TableNeedOn = None
    TableNeedOff = None
    SomeoneHomeId = None
    TableLightHbId = None
    BlackoutId = None
    DelayId = None
    AlbumLightId = None
    OutageWatchId = None
    FreshLightId = None
    FreshDoorId = None
    FreshHumidityId = None
    FreshShowerId = None
}

module ActionName =
    [<Literal>]
    let ConfigUi = "com.sergeytihon.homebridge.config-ui"

    [<Literal>]
    let Switch = "com.sergeytihon.homebridge.switch"

    [<Literal>]
    let Set = "com.sergeytihon.homebridge.set"

    [<Literal>]
    let Adjust = "com.sergeytihon.homebridge.adjust"

    [<Literal>]
    let Readout = "com.sergeytihon.homebridge.readout"

    [<Literal>]
    let NowPlaying = "com.sergeytihon.homebridge.nowplaying"

    /// A Sensor Readout fixed to an air quality sensor: rating, PM2.5 and PM10 on one dial strip.
    [<Literal>]
    let AirQuality = "com.sergeytihon.homebridge.airquality"

    /// Switches a TV between its inputs (HDMI ports, apps): a dial with an input row, or a key.
    [<Literal>]
    let TvInput = "com.sergeytihon.homebridge.tvinput"

    /// Air conditioner: a dial strip (temperature, mode, fan) or one control per key.
    [<Literal>]
    let Ac = "com.sergeytihon.homebridge.ac"

    /// Air purifier: a dial strip (fan speed, air quality, filter) or one control per key.
    [<Literal>]
    let Purifier = "com.sergeytihon.homebridge.purifier"

    /// Energy meter: watts, volts, amps and kWh of a plug, read through the helper.
    [<Literal>]
    let Energy = "com.sergeytihon.homebridge.energy"

    /// Energy total: summed power, current and energy of a list of plugs, average voltage.
    [<Literal>]
    let EnergyTotal = "com.sergeytihon.homebridge.energytotal"

    /// Sensors: temperature and humidity of Tapo hub sensors, or the open doors instead.
    [<Literal>]
    let Sensors = "com.sergeytihon.homebridge.sensors"

    /// TV status: an LG TV's power, input, HDR, Game Optimizer and HGIG, through the helper.
    [<Literal>]
    let TvStatus = "com.sergeytihon.homebridge.tvstatus"

    /// Scene Status: the scene that is set, whether setting it worked, power and bedroom state.
    [<Literal>]
    let SceneStatus = "com.sergeytihon.homebridge.scenestatus"

    /// Scene Controller: sets scenes, the bedroom lights and resets the scene logic, from the
    /// shared Scene Status setup. A dial picks; a key does one thing (or picks, Dynamic).
    [<Literal>]
    let SceneController = "com.sergeytihon.homebridge.scenecontroller"

    /// Washer (homebridge-samsung-washer-local): cycle, stage and time left; Drain/Spin.
    [<Literal>]
    let Washer = "com.sergeytihon.homebridge.washer"

    /// Freshener: when the bathroom air freshener last sprayed; a press sprays now.
    [<Literal>]
    let Freshener = "com.sergeytihon.homebridge.freshener"

    /// Claude: what Claude Code is doing on the helper's Mac, and the plan usage; a press
    /// switches between the two.
    [<Literal>]
    let Claude = "com.sergeytihon.homebridge.claude"

    /// Smart Panel: shows whatever matters now (Now Playing, TV Status, the scene, the
    /// inverter during a power cut, air quality, sensors), drawn by the actions it borrows.
    [<Literal>]
    let SmartPanel = "com.sergeytihon.homebridge.smartpanel"

    /// Scene Status and Scene Controller: drawn from the shared scene setup.
    let isScene(action: string) =
        action = SceneStatus || action = SceneController

    /// Actions drawn by the energy meter code.
    let isEnergy(action: string) =
        action = Energy || action = EnergyTotal || action = Sensors

    /// Actions drawn by the readout code (they share its polling and rendering).
    let isReadout(action: string) =
        action = Readout || action = AirQuality

/// The helper's base URL as the plugin passes it around: with the login, if any, inside it
/// (http://user:pass@host:8765). HelperAuth.js takes it out again and sends it as a header.
/// The shared helper settings win; an action's own (set before 1.15.3) are used only while
/// no shared helper URL is set.
let helperBase (shared: GlobalSettings option) (setting: ActionSetting) =
    let hasUrl(url: string option) =
        (url |> Option.defaultValue "").Trim() <> ""

    let urlOption, userOption, passwordOption =
        match shared with
        | Some g when hasUrl g.HelperUrl -> g.HelperUrl, g.HelperUser, g.HelperPassword
        | _ -> setting.HelperUrl, setting.HelperUser, setting.HelperPassword

    let url = (urlOption |> Option.defaultValue "").Trim()

    match userOption with
    | Some user when user.Trim() <> "" && url.Contains "://" ->
        let afterScheme = url.IndexOf "://" + 3
        let password = passwordOption |> Option.defaultValue ""

        url.Substring(0, afterScheme)
        + System.Uri.EscapeDataString(user.Trim())
        + ":"
        + System.Uri.EscapeDataString password
        + "@"
        + url.Substring afterScheme
    | _ -> url

let inline tryParse<'t>(setting: obj) : 't option =
    SimpleJson.fromObjectLiteral setting
    |> Option.bind(fun json ->
        match Json.tryConvertFromJsonAs json with
        | Ok x -> Some x
        | Error _ -> None)
