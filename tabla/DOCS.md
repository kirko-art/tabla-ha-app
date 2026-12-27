# Табла

Opens from the sidebar. Tap a terminal to see its cable and cores, edit any field and press Save.

- **Colour by:** Status (how well documented), Kind (light, button, common, power), or Live (current HA state of the linked entity).
- **HA entity:** pick from the list; light/switch entities get an on/off toggle in the edit panel.
- **First start:** the app is empty. Press Import and choose your Tabla Excel file.
- **Import / Export:** Excel with sheet `Cores` (terminals) and optional `Devices` (breakers, relays, network). Import replaces what it contains.
- Data is stored in the app's `/data` folder and included in HA backups. Every save is logged in History.
