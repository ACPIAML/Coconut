# IHU models

Each `.json` file here is one IHU model that Coconut offers. The file name is
the model's id. Files in the `boards` folder of the user's data
(`%LOCALAPPDATA%\Coconut` on Windows) are used as well, and replace those here
that have the same name.

IHUs are much alike, so describe a new one by its differences:

```json
{
  "based_on": "volvo-spa-ihu",
  "name": "Volvo SPA+ IHU without hard disk",
  "storage": [{"id": "hdd", "removed": true}]
}
```

`storage` and `options` entries are combined by `id`. Everything else replaces
the value of the other model.

| Field | Meaning |
|---|---|
| `name`, `description` | Shown to the user |
| `machine` | QEMU's machine type, see `qemu-system-arm -M help` |
| `screens` | `name`, `width` and `height` of each screen. All but the first graphics output of QEMU also need `device`, the device's id, and `head`. `button` is a button below the screen, with a `name` and the `key` that is it in QEMU, one of its `QKeyCode` names. The driver display is last, has its own window and the path of QEMU's object as `messages`. `needs` is a device in QEMU: without it, as in an older build, the screen is left out |
| `storage` | The chips and disks that need a dump, see below |
| `usb` | Leave out if there is no USB port, else the QEMU `bus` and `port` for sticks |
| `agent` | `true` if the QEMU board can start `agent/coconut-agent.exe` in Windows CE |
| `android_auto` | Leave out if it cannot be turned on, else for the option: the names of the shared `memory` with the car configuration and of its `lock`, where the `configuration` starts there, the `byte` that decides, and its values that mean `on`. The last is used |
| `shutdown` | Text in the boot log from which on the IHU can shut down by itself. The QEMU board must then act on `system_powerdown` and end QEMU when the IHU has saved its data. Without it, switching off cuts the power |
| `debug_board` | Leave out if there is none, else for the **Debug board** tab: QEMU's `device` and the `path` of the object, and `name` and `description` for each of the `switches` and for the `button` |
| `car` | Leave out if there is none, else for the **Car** tab: the `path` of QEMU's object, which has the properties in `CAR` in `session.py` |
| `internet` | Leave out if the model has none, else for recording its traffic: the `option` that turns it on, the choice that is `off`, and the `netdev` in QEMU |
| `options` | Choices for this model, see below |
| `guide` | Explains dumps in general while an IHU is added, see below |

A `storage` entry has these fields:

| Field | Meaning |
|---|---|
| `id`, `name` | Used in saved machines, and shown |
| `kind` | What a dump must contain: `qspi`, `emmc` or `hdd`. `images.py` recognises them |
| `interface` | QEMU's `-drive if=`: `mtd`, `sd` or `ide` |
| `size` | Bytes of a complete dump, if known |
| `required` | The IHU cannot start without it |
| `missing` | What does not work without it |
| `partitions` | Names of partitions that the user may replace with single dumps |
| `guide` | Explains this dump and how to get it, see below |
| `builder` | `hdd-folders` offers to make this disk from copied folders with `tools/make_hdd.py` |
| `blank_disk` | Offers to make a disk without the files of the car too, and what its window shows: the lists `works`, `missing` and `untested` |
| `pair_with` | The `id` of the eMMC that this QSPI flash describes |

The setup shows the `intro` and first picture of a `guide` on the page, and the
rest in a dialog. All fields are
optional:

| Field | Meaning |
|---|---|
| `intro` | What this is, in a sentence or two |
| `pictures` | `file` in the `pictures` folder next to the model, a `caption`, and for drawings the storage `id` to `highlight` |
| `get` | Numbered steps, each with a `title` and `text` |
| `checks` | How to recognise a good dump |
| `tip` | A last remark |
| `dump` | Only for the model: the pages that show how to dump the car, each with a `title`, `text`, `pictures`, and a `link` with a `name` and `url` for a button |

Photos can be PNG or JPEG files. In SVG drawings, `$text`, `$soft`, `$line`,
`$panel`, `$window`, `$chosen` and `$accent` become the colours of the window,
`$font` its font, and `$fill_ID` and `$stroke_ID` mark the highlighted storage.

An option offers choices that add arguments for QEMU. Its `description` is shown
below its name:

```json
{
  "id": "cores", "name": "Processor cores", "default": "4",
  "choices": [
    {"id": "4", "name": "4, as in the car", "args": ["-smp", "4"]},
    {"id": "2", "name": "2", "args": ["-smp", "2"]}
  ]
}
```
