module StreamDeck.Homebridge.PiModel

open Elmish
open StreamDeck.Homebridge
open StreamDeck.SDK.Dto
open StreamDeck.SDK.PiModel

type PiModel = {
    IsDevMode: bool
    ReplyAgent: MailboxProcessor<PiCommand> option
    ServerInfo: Domain.GlobalSettings
    /// Stream Deck has sent the shared settings. Until then they must not be saved, or the
    /// defaults would overwrite the real ones.
    GlobalsLoaded: bool
    Client: Result<Client.HomebridgeClient, string>

    IsLoading: Result<bool, string>
    Accessories: Map<string, Client.AccessoryDetails>
    SwitchAccessories: Map<string, Client.AccessoryDetails>
    RangeAccessories: Map<string, Client.AccessoryDetails>
    ReadoutAccessories: Map<string, Client.AccessoryDetails>
    Layout: Client.RoomLayout[]

    ActionType: string option
    /// True when the action sits on a Stream Deck+ dial rather than a key.
    IsEncoder: bool
    ActionSetting: Domain.ActionSetting
    /// Energy: the plugs the helper can read (None: not asked yet).
    PowerDevices: Result<Energy.PowerDevice[], string> option
    /// Energy: the helper is looking for plugs.
    PowerDevicesLoading: bool
    /// Sensors: the Tapo hub sensors the helper reads (None: not asked yet).
    Sensors: Result<Sensors.Sensor[], string> option
    /// TV Status: the TVs the helper reads (None: not asked yet).
    TvStatuses: Result<TvStatus.Tv[], string> option
    /// Scene setup: the Tapo lights the helper reads, with their saved looks (None: not asked yet).
    Lights: Result<SceneStatus.Lights, string> option
    /// Scene setup: how saving a look went ("" for nothing to say).
    LightNote: string
}

[<RequireQualifiedAccess>]
type PiMsg =
    | PiConnected of startArgs: StartArgs * replyAgent: MailboxProcessor<PiCommand>
    | GlobalSettingsReceived of Domain.GlobalSettings
    | ActionSettingReceived of Domain.ActionSetting

    | UpdateServerInfo of Domain.GlobalSettings
    | Login of manual: bool
    | SetHomebridgeClient of Result<Client.HomebridgeClient, string>
    | Logout
    | GetData
    | SetData of Client.AccessoryDetails[] * Client.RoomLayout[]
    | ResetLoading of error: string
    | SelectActionType of actionType: string option
    | SelectAccessory of uniqueId: string option
    | SelectCharacteristic of characteristicType: string option
    | ChangeTargetValue of targetValue: float option
    | ChangeSpeed of speed: int option
    | ChangeLabel of label: string option
    /// What one button shows and does (ActionSetting.Control). None: Dynamic.
    | ChangeControl of control: string option
    | ChangeSlot of slot: int option
    | ChangeSmartAbove of watts: float option
    | ChangeWasherUrl of url: string option
    | ChangeHelperUrl of url: string option
    | ChangeHelperLogin of user: string option * password: string option
    | SelectAcKey of acKey: string option
    | SelectMainSwitch of uniqueId: string option
    | ChangeNowPlayingKey of command: string option * display: string option * skipSeconds: int option
    | ChangeNowPlayingDial of volumeStep: int option * pressTurnSkip: bool option
    | ToggleTvInput of identifier: int
    | RenameTvInput of identifier: int * name: string
    | MoveTvInput of identifier: int * delta: int
    | ToggleEnergyReading of reading: string
    | LoadPowerDevices of rescan: bool
    | SetPowerDevices of Result<Energy.PowerDevice[], string>
    | SelectPowerDevice of Energy.PowerDevice option
    | TogglePowerDeviceInList of Energy.PowerDevice
    | SelectKeyInput of inputId: int option
    | LoadSensors
    | SetSensors of Result<Sensors.Sensor[], string>
    | ToggleSensorInList of Sensors.Sensor
    | RenameSensor of sensorId: string * name: string
    | LoadTvStatuses
    | SetTvStatuses of Result<TvStatus.Tv[], string>
    | SelectStatusTv of tvId: string option
    | SelectStatusVolume of uniqueId: string option
    /// TV Status: the input the Apple TV is on (None: auto, "none": off).
    | SelectStatusAtvInput of inputId: string option
    | RenameStatusInput of inputId: string * name: string
    | MoveStatusInput of inputId: string * delta: int
    | ToggleStatusInput of inputId: string
    | ChangeScene of Domain.SceneConfig
    | LoadLights
    | SetLights of Result<SceneStatus.Lights, string>
    /// Saves the light's current look for a scene (light id, scene switch id).
    | LearnLook of light: string * look: string
    | LookLearned of result: string
    | EmitEvent of payload: int option

let init isDevMode =
    fun () ->
        let state = {
            IsDevMode = isDevMode
            ReplyAgent = None
            ServerInfo = {
                Host = "http://CHANGE_ME_HOMEBRIDGE_HOST:8581"
                UserName = "admin"
                Password = "admin"
                UpdateInterval = 3
                HelperUrl = None
                HelperUser = None
                HelperPassword = None
                Scene = None
                SmartSources = None
                SmartOrder = None
                Supply = None
            }
            GlobalsLoaded = false
            Client = Error null
            IsLoading = Ok false
            Accessories = Map.empty
            SwitchAccessories = Map.empty
            RangeAccessories = Map.empty
            ReadoutAccessories = Map.empty
            Layout = [||]
            ActionType = None
            IsEncoder = false
            ActionSetting = Domain.emptyActionSetting
            PowerDevices = None
            PowerDevicesLoading = false
            Sensors = None
            TvStatuses = None
            Lights = None
            LightNote = ""
        }

        state, Cmd.none
