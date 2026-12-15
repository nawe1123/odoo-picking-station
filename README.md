# Odoo picking station

**A warehouse screen for Odoo deliveries: the office sends orders to the warehouse, operators
pick them from a printed sheet built for a laser printer and a pair of gloves, and every step is
written back to Odoo through a whitelist that cannot validate, cancel or touch stock. It keeps
working when the internet drops.**

> I built and maintain this for a real warehouse, where it is in daily use. This is the public
> version, published with **synthetic data only**: the demo runs against an in-memory Odoo with
> invented customers, products and orders. The user interface and the code comments are in
> Spanish (Argentina), the language of the people who use it.

| Warehouse screen | Office screen |
|-|-|
| ![Warehouse screen: orders to pick, sorted by the day they leave](docs/deposito.png) | ![Office screen: open Odoo deliveries waiting to be sent to the warehouse](docs/oficina.png) |

## Try it in one minute

```bash
pip install -r requirements.txt
python deposito/deposito.py --demo
```

It opens the warehouse screen on `http://127.0.0.1:8766/deposito` (the office one is at `/oficina`),
against a fake Odoo (`deposito/demo_odoo.py`).
Send an order from **Oficina**, pick it in **Depósito**, mark it **Salió**: the demo Odoo receives
the same writes the real one would, and a new order arrives every two minutes. Nothing leaves memory.

## Why this is harder than it looks

| Problem in the real warehouse | What the program does |
|-|-|
| **Odoo's stock is not trusted.** Most open deliveries sit in *Waiting* because stock counts are behind. | Deliveries are not filtered by availability: the warehouse sees what the office sends. The sheet shows Odoo's on-hand quantity *at print time*, as a hint, never as a gate. |
| **The measure is not in the product.** A "cut to size" product is one code; the length lives in a note line under it in the sales order. | Sale-order notes are kept **in their place**, in the order of the quote. Delivery notes (after the shipping line) go to the top; notes under lines shipped in another partial delivery are kept apart, never dropped. A cut-to-size line without a note raises an alert. `verificar.py` reads the generated PDF back and checks that every move and every note made it. |
| **An integration that can write is an integration that can break things.** | `cliente_odoo.py` refuses any write that is not on a short list (`ESCRITURA`): one selection field, one date, the urgent star, and an internal note that never emails the customer. No validate, no cancel, no stock. The check runs before the request leaves, and the tests try validating, deleting and writing other models. |
| **The internet drops.** | Every action is stored locally first (SQLite) and queued for Odoo. The warehouse keeps working; the queue resumes in order when Odoo answers, and a write Odoo rejects is shown to the office instead of blocking the rest. |
| **People also use Odoo directly.** | Each sync reconciles both ways: if someone changes the field in Odoo, the program takes it; if the program marked something while it could not write, it catches Odoo up. Orders changed or cancelled after they were sent are flagged on the card. |
| **A cheap laser printer leaves ghosts.** | The sheet is pure black, no fills, large quantities and a box to tick per line. A built-in test page measures the ghost distance to tell drum from fuser. |
| **The office PC must reach the warehouse PC without anyone typing a link.** | A one-file Windows connector finds the warehouse PC on the LAN and asks to join; the warehouse screen shows a 4-digit code and a *Permitir* button. Only private-network addresses may ask, and DNS-rebinding hosts are rejected. |
| **Nobody goes to the warehouse to update it.** | `actualizador.py` installs a new version only if its manifest is signed (`ssh-keygen -Y verify`) by a key listed in a root-owned file, the package hash matches, and the version is newer. It waits until nobody has touched the screen for 10 minutes, restarts the service, and rolls back on its own if the new version does not answer. Its self-test signs real packages, including a tampered one and one that tries to write outside its folder. |

## How it fits together

```
Odoo (JSON-2 API) ◄──── whitelisted writes (queue) ────┐
      │                                                 │
      │ every 45 s: open deliveries, moves, sale lines  │
      ▼                                                 │
pedidos.py ── builds each order ──► estado.py (SQLite: state, queue, history)
                                         │
                       deposito.py (HTTP server, systemd service on Linux)
                        │                │                   │
             web/ (one page,      hoja_pdf.py          conectar.py
             two screens)         picking sheet        LAN pairing
                                  → CUPS printer
```

| File | What it does |
|-|-|
| `deposito/deposito.py` | HTTP server, sync thread, permissions per screen, printing with `lp` |
| `deposito/pedidos.py` | Odoo deliveries → orders with lines, notes, alerts and a content hash |
| `deposito/estado.py` | Local state, the write queue and the reconciliation with Odoo |
| `deposito/cliente_odoo.py` | Odoo JSON-2 client with the write whitelist |
| `deposito/hoja_pdf.py` | The picking sheet (reportlab, standard fonts only) |
| `deposito/conectar.py` | Pairing an office PC with a 4-digit code |
| `deposito/actualizador.py` | Signed remote updates with rollback |
| `deposito/campo_odoo.py` | Creates the two custom fields and their views in Odoo (run once, by an admin) |
| `deposito/demo_odoo.py` | The in-memory Odoo for the demo and the tests |
| `deposito/linux/instalar.sh` | Installer for the warehouse PC (Linux Mint): service, firewall, printer, updates |

## Install for real

1. In Odoo, create the fields once: `python deposito/campo_odoo.py --crear` (with an admin API key in `.env`).
2. Create your signing key once (`python deposito/publicar_version.py --crear-clave`): only
   packages signed with it will ever install. Then build the package with
   `python deposito/empaquetar_linux.py`, unpack it on the warehouse PC (Linux Mint) and run
   `bash linux/instalar.sh`. It asks for the Odoo URL and an API key, the people on each
   side and the printer, and installs a systemd service.
3. On the office PC (Windows): double-click `Conectar Oficina.cmd` and press *Permitir* on the warehouse screen.

Configuration is a `.env` file (see `.env.example`). The full list of settings is at the top of
`deposito/deposito.py`. Field names, cut-to-size product codes and the time zone are configurable,
so it adapts to an Odoo where things are named differently.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q                                   # orders, whitelist, full flow, offline queue, PDF content
python deposito/actualizador.py --autoprueba   # signed updates (needs ssh-keygen)
```

CI runs all of the above, checks the shell scripts parse, and starts the demo server.

## Limits

- Written against Odoo 19 (JSON-2 API). Older versions need the JSON-RPC client instead.
- One warehouse, one printer. Several warehouses would need the picking-type filter per screen.
- The picking sheet is A4 and in Spanish.
