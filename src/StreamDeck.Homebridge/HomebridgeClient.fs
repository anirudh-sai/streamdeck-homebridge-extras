module StreamDeck.Homebridge.Client

open Fable.SimpleHttp
open Fable.SimpleJson

type AuthResult = {
    access_token: string
    expires_in: int
    token_type: string
}

type AccessoryDetails = {
    aid: int
    iid: int
    uuid: string
    ``type``: string
    humanType: string
    serviceName: string
    serviceCharacteristics: AccessoryServiceCharacteristic[]
    instance: AccessoryInstance
    uniqueId: string
    /// Manufacturer, model and so on, from the accessory's information service.
    accessoryInformation: AccessoryInformation option
}

and AccessoryInformation = {
    Manufacturer: string option
    Model: string option
}

and AccessoryServiceCharacteristic = {
    uuid: string
    ``type``: string
    description: string
    value: obj option
    format: string
    unit: string option
    maxValue: int option
    minValue: int option
    minStep: int option
    canWrite: bool
}

and AccessoryInstance = {
    name: string
    username: string
    ipAddress: string
    port: int
    services: string[]
    connectionFailedCount: int
}

type RoomLayout = {
    name: string
    services: AccessoryInfo[]
}

and AccessoryInfo = {
    uniqueId: string
    aid: int
    iid: int
    uuid: string
    customName: string option
}

type ConfigEditorInfo = { bridge: BridgeInfo }

and BridgeInfo = {
    name: string
    username: string
    port: int
    pin: string
}

/// The accessories list read with the browser's own JSON.parse: Homebridge's answer is large
/// (half a megabyte), and Fable.SimpleJson took about a quarter of a second for it, every
/// poll, holding up everything drawn meanwhile (scrolling titles stuttered).
module private FastJson =
    // Numbers read as ints are floored, as Fable.SimpleJson did.
    open Fable.Core
    open Fable.Core.JsInterop

    [<Emit("JSON.parse($0)")>]
    let parse(text: string) : obj = jsNative

    [<Emit("($0 == null)")>]
    let private missing(value: obj) : bool = jsNative

    [<Emit("(typeof $0 === 'number')")>]
    let private isNumber(value: obj) : bool = jsNative

    [<Emit("Array.isArray($0)")>]
    let private isArray(value: obj) : bool = jsNative

    let private field (o: obj) (key: string) : obj =
        if missing o then null else o?(key)

    let str o key =
        let v = field o key
        if missing v then "" else string v

    let strOpt o key =
        let v = field o key
        if missing v then None else Some(string v)

    let int' o key =
        let v = field o key

        if isNumber v then
            int(System.Math.Floor(unbox<float> v))
        else
            0

    let intOpt o key =
        let v = field o key

        if isNumber v then
            Some(int(System.Math.Floor(unbox<float> v)))
        else
            None

    let bool' o key =
        match field o key with
        | :? bool as b -> b
        | _ -> false

    let arr o key : obj[] =
        let v = field o key
        if isArray v then unbox v else [||]

    let valueOpt o key =
        let v = field o key
        if missing v then None else Some v

    let accessories(text: string) : AccessoryDetails[] =
        parse text
        |> unbox<obj[]>
        |> Array.map(fun a ->
            let instance = field a "instance"
            let info = field a "accessoryInformation"

            {
                aid = int' a "aid"
                iid = int' a "iid"
                uuid = str a "uuid"
                ``type`` = str a "type"
                humanType = str a "humanType"
                serviceName = str a "serviceName"
                serviceCharacteristics =
                    arr a "serviceCharacteristics"
                    |> Array.map(fun c -> {
                        uuid = str c "uuid"
                        ``type`` = str c "type"
                        description = str c "description"
                        value = valueOpt c "value"
                        format = str c "format"
                        unit = strOpt c "unit"
                        maxValue = intOpt c "maxValue"
                        minValue = intOpt c "minValue"
                        minStep = intOpt c "minStep"
                        canWrite = bool' c "canWrite"
                    })
                instance = {
                    name = str instance "name"
                    username = str instance "username"
                    ipAddress = str instance "ipAddress"
                    port = int' instance "port"
                    services = arr instance "services" |> Array.map string
                    connectionFailedCount = int' instance "connectionFailedCount"
                }
                uniqueId = str a "uniqueId"
                accessoryInformation =
                    if missing info then
                        None
                    else
                        Some {
                            Manufacturer = strOpt info "Manufacturer"
                            Model = strOpt info "Model"
                        }
            })

/// How long the last accessories answer took to read, and its size (for the log).
let mutable lastParseMs = 0.0
let mutable lastParseBytes = 0

module private Api =
    let inline private sendWithAuth (auth: AuthResult) (req: HttpRequest) =
        req
        |> Http.headers [
            Headers.contentType "application/json"
            Headers.authorization $"{auth.token_type} {auth.access_token}"
        ]
        |> Http.send

    let authenticate(serverInfo: Domain.GlobalSettings) =
        async {
            let body =
                Json.serialize {|
                    username = serverInfo.UserName
                    password = serverInfo.Password
                |}

            let! response =
                Http.request $"{serverInfo.Host}/api/auth/login"
                |> Http.method POST
                |> Http.content(BodyContent.Text body)
                |> Http.header(Headers.contentType "application/json")
                |> Http.withTimeout 5_000
                |> Http.send

            return
                if response.statusCode = 201 then
                    Json.tryParseAs<AuthResult> response.responseText
                else
                    let msg = $"Cannot authenticate to the server.\nResponse:{Json.serialize response}"
                    Error msg
        }

    let getAccessories host (auth: AuthResult) =
        async {
            let! response =
                Http.request $"%s{host}/api/accessories"
                |> Http.withTimeout 20_000
                |> sendWithAuth auth

            return
                if response.statusCode = 200 then
                    let t0 = System.DateTime.Now

                    let parsed =
                        try
                            Ok(FastJson.accessories response.responseText)
                        with e ->
                            Error $"Cannot read the accessories list: {e.Message}"

                    lastParseMs <- (System.DateTime.Now - t0).TotalMilliseconds
                    lastParseBytes <- response.responseText.Length
                    parsed
                else
                    Error $"Cannot get accessories list from {host}. {response.responseText}"
        }

    let getAccessoriesLayout host (auth: AuthResult) =
        async {
            let! response =
                Http.request $"%s{host}/api/accessories/layout"
                |> Http.withTimeout 20_000
                |> sendWithAuth auth

            return
                if response.statusCode = 200 then
                    Json.tryParseAs<RoomLayout[]> response.responseText
                else
                    Error $"Cannot get room layout from {host}. {response.responseText}"
        }

    let setAccessoryCharacteristic
        host
        (auth: AuthResult)
        (uniqueId: string)
        (characteristicType: string)
        (value: obj)
        =
        async {
            let body =
                Json.serialize {|
                    characteristicType = characteristicType
                    value = value
                |}

            let! response =
                Http.request $"%s{host}/api/accessories/{uniqueId}"
                |> Http.method PUT
                |> Http.content(BodyContent.Text body)
                |> Http.withTimeout 5_000
                |> sendWithAuth auth

            return
                if response.statusCode = 200 then
                    Json.tryParseAs<AccessoryDetails> response.responseText
                else
                    Error
                        $"Cannot set accessory '{uniqueId}' characteristic '{characteristicType}' to '{value}'. {response.responseText}"
        }

    let getAccessory host (auth: AuthResult) (uniqueId: string) =
        async {
            let! response =
                Http.request $"%s{host}/api/accessories/{uniqueId}"
                |> sendWithAuth auth

            return
                if response.statusCode = 200 then
                    Json.tryParseAs<AccessoryDetails> response.responseText
                else
                    Error $"Cannot get accessory by id '{uniqueId}'. {response.responseText}"
        }


type HomebridgeClient(settings: Domain.GlobalSettings) =
    let mutable expiresAt = System.DateTime.Now
    let mutable authResult = None

    let getAuth() =
        async {
            let now = System.DateTime.Now

            match authResult with
            | Some res when now < expiresAt -> return Ok res
            | _ ->
                let! resp = Api.authenticate settings

                match resp with
                | Ok authResult' ->
                    authResult <- Some authResult'
                    let lifetime = System.TimeSpan.FromSeconds(float(authResult'.expires_in - 10 * 60))
                    expiresAt <- now + lifetime

                    return Ok authResult'
                | Error err -> return Error err
        }

    member _.Host = settings.Host

    member _.TestAuth() =
        async {
            match! getAuth() with
            | Ok _ -> return Ok()
            | Error err -> return Error err
        }

    member _.GetAccessories() =
        async {
            match! getAuth() with
            | Ok auth -> return! Api.getAccessories settings.Host auth
            | Error err -> return Error err
        }

    member _.GetAccessoriesLayout() =
        async {
            match! getAuth() with
            | Ok auth -> return! Api.getAccessoriesLayout settings.Host auth
            | Error err -> return Error err
        }

    member _.SetAccessoryCharacteristic (uniqueId: string) (characteristicType: string) (value: obj) =
        async {
            match! getAuth() with
            | Ok auth -> return! Api.setAccessoryCharacteristic settings.Host auth uniqueId characteristicType value
            | Error err -> return Error err
        }

    member _.GetAccessory(uniqueId: string) =
        async {
            match! getAuth() with
            | Ok auth -> return! Api.getAccessory settings.Host auth uniqueId
            | Error err -> return Error err
        }
