## 0.1.40
- The box window opens with one line per wire: RCD, breaker, main panel, wire number, terminal in the box, end (socket, light, device). Solid lines are known, dashed ones still need something.
- **＋ Add end** starts with the end: what the box feeds, then its terminal, then the wire number. Names already written in the panel are offered.
- The wire number on each line can be changed; two wires then change places.
- Red warning when a phase wire is on PE or N, or two phases meet on one terminal.
- The picture of the box and all other fields are behind two lines, one press away.
- The whole app is in English. Notes that have an English version show it; the Macedonian note is kept and search still finds it. Typing Macedonian names still works. A copy of the data is kept before the change.

## 0.1.39
- Junction boxes are made of parts: клеми, клеми on two levels (12a front, 12b back), мост, N bar, PE, Wago connectors and loose wires. Add them with the ＋ buttons under the picture in the box window. Boxes you already have stay as they are.
- The picture shows each wire in its colour: above the клема what comes in, below it what leaves. Press a клема to see its wires, label it or give it two levels.
- A мост really connects: the circuit goes on through it in the wizard and in Кола. All places on a Wago are one point. N and PE are where a wire ends, so a circuit does not run on through them.
- The wizard shows the same picture when it asks where a wire lands. Blue is offered N and yellow-green PE when the box has them.
- "Number them in order" skips клеми that are bridged to a used one.
- Excel export and import keep the parts.

## 0.1.38
- Fixed: with the wizard open, the edit window opened behind it. It now opens on top, and the wizard shows what you save there and goes on when that answers its question.
- Fixed: messages like "Непознато 7" were hidden behind the wizard on a phone.
- Fixed: Esc in an edit window closed the wizard too.

## 0.1.37
- New: **Поврзи**, a step by step wizard. It follows one wire from the панел to its end, one question at a time: what feeds the клема, where the cable goes, on which клема in the box, what goes out from there, and which wires are on the lamp, socket or switch. Start with a шина, the осигурувачи or the relays.
- **Не знам** on every question: it gets a number (Непознато 7) and you go on. Write the number on the wire, and answer later from the list **Непознати**.
- It suggests the likely answer: the same осигурувач as the клема before, the next relay, the box in the same room, or numbering a whole cable in order.
- Wire colours are optional. For a lamp brown → L and blue → N are filled in for you to check, and you can skip the step.
- What is already entered is not asked. Press any line of the path to change it. On a wide screen the circuit is drawn next to the questions.
- Lamps and other devices can now be points of their own, like switches and sockets: a cable from the панел can go straight to one.

## 0.1.36
- New view **Кола**: one circuit as nodes, from the осигурувач through relays, клеми and boxes to the lights. What is on now is yellow, what is missing is red. Choose an осигурувач, relay, box, switch, room, клема or light at the top.
- Drag from a dot to another dot to connect; press a wire to remove it. These are the same links as in Мапа and Табела.
- Next to it, your house: the plan of each floor and 3D. Add your own plan as a file (house export .zip with `house.json` and `entities.json`); it stays in the app's data. Boxes without a place show dashed in their room: drag them to the right spot and set the height.
- Press a node and its place lights up in the house, and the other way round. On a phone the two are tabs.
- When a light клема has no HA entity and only one free light is in its room, the app offers to link it.
- Fixed: the page did not load fully before the first import.

## 0.1.35
- Boxes: an output cable can now go to any switch, socket or box you already have. Type a new name to create it. The cable then also shows in that point's window.
- Output cables have a type (3×1.5, 3×2.5, 5×1.5, 5×2.5 or your own) and a line for each wire: from which клема in the box, to which клема at the other end. Leave wires empty until you know them.
- Switches have клеми: обичен 2, наизменичен 3, вкрстен 4. Several switches can share one L. Wires can come from a box or straight from the panel.
- A yellow-green wire that is not used as earth gets a warning.

## 0.1.34
- Link fields: once something is connected, it takes the full width with its name and cable, and only a small + stays for adding another. Press the name to change it, × to remove it. Relay pins take one клема, so they have no +.
- "Слободно · not used" can go into any link field: contacts and pins of a relay, outputs of an осигурувач, the feed of a клема. A real link replaces it.
- ○ Слободно on the Мапа now also marks осигурувачи, relays and network ports. They are striped, have a filter in Табела and no longer count under No HA entity.
- Low voltage: one клема per voltage and шина, for example "2 · 5 V". V1, V2… are gone. Type "2 5V" or choose it from the list. Bridged V клеми are merged once at start; links, notes and supplies are kept, and the old file stays as tabla-before-voltages.json.

## 0.1.33
- Low voltage colours: 5 V red, 12 V yellow, GND black, on the Мапа, in the windows and in Табела.
- Status Check is orange, so it is not confused with 5 V. Red stays for warnings.

## 0.1.32
- ○ Слободна on the Мапа: tap or drag across the клеми that are not connected to anything and mark them in one step. It sets kind Spare (now shown as Слободна) and status confirmed. The same button is in the клема window. Pick only marked клеми to remove the mark.
- Free клеми have a striped tile, are named "1-7 · Слободна · cable" and no longer count under No HA entity or No breaker. Табела has a filter Слободни.
- A warning shows when a клема is marked Слободна but something feeds it or it is connected, with a button to remove the mark.

## 0.1.31
- Мапа: the name and type of each cable stand above its клеми. Point at a клема to see its name.
- Клеми show number and name everywhere there is room: "1-13 · светло таван" instead of only "1-13". The name is the note; without a note it is the cable and the kind.
- Осигурувачи are named by what they feed. Fill in Circuit to use your own name.
- Search finds an осигурувач or relay by the клеми it feeds.
- Names are only for display. Nothing you entered is changed.

## 0.1.30
- Fixed: on the Мапа some relays of a multi-channel board were hidden behind the next relay. All channels show again on every screen.
- Fixed: on a phone, wide breakers and the RCD no longer overlap their neighbours or run off the edge.
- Fixed: in the Табела the Status, Comment and Note columns had no width. They show again; scroll the table sideways on smaller screens.

## 0.1.29
- Мост: bridges look like jumper bars on the Мапа. Neighbouring клеми share one bar with one name; low-voltage bars show their voltage.
- ⛓ Мост: tap the клеми (or drag across them with a mouse) and connect them. The name is suggested: N, PE, L1.
- Tap a bar to open the whole bridge: rename it, add or remove клеми, see what feeds it, disconnect all.
- Клема window: "connected with" takes a клема or a bridge name, and one tap connects the next клема.
- Табела: the Мост column takes a клема (1-13) or a bridge name and shows what it is connected with.
- The app asks before it joins two bridges or puts different voltages on one bridge.

## 0.1.28
- The Мапа uses the full width of the screen, with bigger клеми, осигурувачи and relays on laptops and large monitors.
- Bigger windows with bigger text. On a large monitor the relay board window has three columns: contacts, input and supply, Home Assistant.
- Phone: large клеми, one line per relay pin, Export / Import / History in a ⋯ menu, and buttons that jump to each шина.
- The search bar stays at the top while you scroll.

## 0.1.27
- Relay boards have two Home Assistant entities: the output (relay, COM / NO / NC) and the input (button, 5V / IN / GND), each with its live state.
- Pick the device, the output or the input and the other two fill in from the same device, with node and IP. When a device has more than one possible output, you choose it.
- Табела › Релеи: separate columns for HA output and HA input. Boards already linked get their input filled in.

## 0.1.26
- Relay boards: the input has its three screws, 5V, IN and GND, separate from the supply PWR+ / PWR−. The name printed on the board stands next to each pin.
- ESP node and IP come from Home Assistant when a board is linked to an ESPHome entity or device, and follow it when they change. They sit on the right side, under Device and Entity; tap the IP to open the board's own page. Boards that are not in Home Assistant can still be typed.
- Табела › Релеи: HA entity stands next to Board and fills node and IP in the same row.

## 0.1.25
- Релеј 1-10 are now three separate single-relay boards each: "Relay 3 · Top / Middle / Bottom", stickers 3T / 3M / 3B, drawn as a vertical stack. Existing 3-channel modules named "Релеј N" are converted on the first start (old input to COM, old output to NO), after a copy of the data is saved as tabla-before-boards.json.
- Each board has its own ESP node, IP, HA entity and pins PWR+, PWR−, COM, NO, NC, IN.
- COM, NO and NC can each be "fed by" or "goes to": breaker, клема, another board's contact, Разделник screw, кутија or text. The link also shows, and can be removed, at the other end.
- Табела › Релеи has a table for the boards; ← / → switches a contact's direction.
- A клема shows which board contact or IN it goes to.

## 0.1.24
- Влез · fed from on every клема, in the window and as a table column: choose a breaker, RCD pole, relay channel, Разделник screw or type text. It is the same link as the device's Оди кон, so it can be added or removed on either side.
- Picking from a suggestion list adds the item at once, also on phones.
- Fix: L1 / L2 / L3 buttons on chips were cut off.

## 0.1.23
- New Kind for клеми: Neutral N (blue).

## 0.1.22
- Low-voltage клеми: a terminal rail can have its own block V1…Vn in front of клема 1, in bridged groups. Existing numbers and links do not change.
- Voltage (5 V, 12 V, GND, unknown) and Влез · fed by are shared by the whole bridged group; Оди кон is set per клема.
- Warning when a low-voltage клема is linked to the 230 V side.
- Excel export and import include the new клеми, Voltage, Fed by and Goes to.

## 0.1.21
- Влез · fed by can name the RCD pole: tap L1 / L2 / L3 on the RCD chip, or pick "RCD 4-1 · L2" from the list. Fed by on the breaker and on its клеми shows the pole.

## 0.1.20
- Breakers (fuses, RCD, Разделник) get Влез · fed by, like relays: set it in the window, or it is filled in from an upstream breaker's Оди кон (e.g. RCD L2 → Осигурувач 4-3). New Влез column in Табела › Осигурувачи.
- Fed by on a клема shows the whole chain: "RCD 4-1 · L2 → Осигурувач 4-3".

## 0.1.19
- Multi-pole breakers (e.g. RCD) get a separate Оди кон per pole: L/N for 2-pole, L1 L2 L3 for 3-pole, L1 L2 L3 N for 4-pole. Existing values stay on pole 1.
- Fed by shows the pole ("Осигурувач RCD · L1"). Poles go up to 4.
- Табела › Осигурувачи shows one line per pole for multi-pole breakers.
- Breaker-row devices have a Type: ⚡ Осигурувач, 🛡 RCD or ▤ Разделник (distribution block). A Разделник has bars × screws (default 4 × 9), a conductor (N / PE / L) and its own Оди кон per screw; Fed by on a клема shows e.g. "Разделник 5-19 · N2/5".
- A relay that is a whole board can be turned into a module of 3, 4, 8 or 16 channels (K1…Kn), each with its own input, output and entity.

## 0.1.18
- Fix: linking a panel cable to a point could get stuck (a confirmation dialog that the Home Assistant app may not show, and phone keyboards not sending Enter). Picking a cable from the list now links it at once.
- Linking a cable to a point no longer overwrites the cable's description ("Cable from…"); the link is stored separately. A cable linked elsewhere is moved, with a note.
- Cable picker shows each cable's description, or the point it is already in.
- Works without naming the point first.

## 0.1.17
- Кутии becomes Точки · points, with a type: 📦 Кутија (junction box), 🎚 Прекинувач (switch box), 🔌 Приклучница (outlet). Existing boxes stay Кутија.
- Switch boxes list the switches inside: what each controls (lamp, relay channel, text) and its HA entity.
- Outlets have a number of sockets and an HA entity (smart plug).
- Клеми are optional; "lands on клеми" only shows when the point has клеми.
- Type column and type filters in the table. Export/Import carry type, sockets, entity and switches.

## 0.1.16
- Junction box cable picker shows each panel cable with its шина, клеми range and cable type (e.g. "Кабел 01 · Шина 1 · 1-12 – 1-15 · NYM 5×2.5"), sorted by rack position, plus which box it is already linked to.

## 0.1.15
- Junction boxes: Влезни кабли (input cables) from the panel or another box, with the клеми each lands on; add with "+ Add cable from panel or another box".
- Излезни кабли (output cables) per box: kind (светилка, приклучница, прекинувач, кутија, уред, other), name, room, location, клеми, HA entity, status. Each opens in its own window.
- Full path everywhere: breaker → relay channel → клеми → box → lamp/outlet. Breakers show what they feed, down to the outputs.
- Кутии table: Влез and Излез columns, "No input" and "No output" filters.
- Export/Import: new Outputs sheet; Boxes sheet gets a lands column.

## 0.1.14
- Relays named "Релеј N" are now modules of 3 channels (K1–K3). Each channel has its own Влез (fed by), Излез (goes to), HA device, entity, note and status. K1 keeps the relay's existing data; other relays (e.g. "8-ch board") stay as they are.
- Мапа shows each module as a block of 3 channels; Табела › Релеи has one row per channel, grouped by module. "+ Add" adds a whole module.
- Fed by follows the chain: breaker → relay channel → клема.
- Breakers are named шина-number (Осигурувач 4-7); Оди кон accepts "Релеј 4 K2" (one channel) or "Релеј 4" (all three).

## 0.1.13
- Мапа shows the panel as 8 шини (DIN rails) numbered top to bottom: клеми, breaker rows and relay boards each in their own шина. Move a шина with ▲▼; rename it inline.
- Клеми are labelled шина-клема (1-12 instead of A12) everywhere; table rail tabs are "Шина N".
- Breakers: new "Оди кон · goes to" field with one or more points — клеми (1-12, ranges 1-12..1-14), relays, junction boxes or free text. Chips in the edit window, text in the table.
- "Fed by" shown on клеми, relays and junction boxes; "No breaker" filter for клеми.
- Wording: Стеги → Клеми, терминали → клеми.
- Export: Cores sheet gets a Шина column; Devices sheet a goes column.

## 0.1.12
- Bridge tags (Мост): terminals with the same tag are physically connected.
- Табела: new Мост column — pick a tag from the list or type one; each tag gets its own colour.
- Edit window: tag chips, "+ new tag" (suggests the next free letter), "none", and "Connected with" links to the other terminals.
- Filter chips per tag, plus a warning chip for tags used on only one terminal.
- Мапа: coloured stripe and tag under connected terminals; tap a Мост chip to outline one bridge.
- Export/Import include a Bridge column.

## 0.1.11
- New Табела tab "Кутии · junction boxes": boxes grouped by room (HA area) with name, location, клеми count, note and status.
- Add a box in a room or in another room; remove with ×; all changes logged in History.
- Edit window per box with an optional list of what each клема joins.
- "Cables from panel" fills in from cables whose "Cable from…" names the box; "Cable from…" now suggests your boxes.
- Export/Import include a Boxes sheet.
- Phone: section and rail tabs no longer overlap; they wrap onto a second line.

## 0.1.10
- Tapping a network port, breaker, relay or terminal on the map opens the edit window.
- Clicking a row in the breakers/relays/network tables opens the edit window.
- Dark theme: brighter text, labels, headers and lines.

## 0.1.9
- Табела has section tabs: terminals, breakers, relays, network.
- Breakers, relays and network ports are editable in the table: number, poles, rating, circuit, note, HA device, HA entity, status.
- Add or remove breakers/relays/ports, add a new row, rename a row; all logged in History.
- Edit window for breakers/relays/ports (⤢ button).

## 0.1.8
- Cable description and type are editable (cable header row in Табела, and in the edit window); the change applies to all wires of that cable.
- Network patch panel has ports 1–24: missing ports are added as empty "unknown" ports.

## 0.1.7
- Click a row number in Табела to open an edit window: big Kind and Status buttons, searchable Area / Device / Entity pickers (filtered by each other), live state with toggle, same-cable tiles, Save & next.

## 0.1.6
- Fix: the app now receives the Home Assistant token, so live states, areas, devices and entities load.

## 0.1.5
- Link to Home Assistant: Room picks from HA areas, new Device column picks HA devices, picking an entity fills in room and device.
- Entity list shows the chosen device first and warns when an entity is already used on another terminal.
- Excel export/import has a new "HA device" column.

## 0.1.4
- Табела redesigned: full width, rail tabs, quick filters (to check, unknown, no HA entity), cable header rows, coloured Kind and Status, live entity state, Esc to undo a cell.

## 0.1.3
- New Табела view: edit all terminals in a table, filter by rail or search, changes save per cell.

## 0.1.2
- Home Assistant pulls prebuilt images from GHCR instead of building on the device.

## 0.1.1
- No schedule data in the repository: the app starts empty, load yours with Import.
- Import also reads the Devices sheet (breakers, relays, network).

## 0.1.0
- First version: rail map, edit and save, live states and toggle, Excel import/export, history.
