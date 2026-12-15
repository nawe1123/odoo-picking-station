#!/usr/bin/env bash
# Desinstala el programa del depósito — de esta PC.
# Pregunta antes de borrar la configuración (tiene la clave de Odoo) y los pedidos guardados.
#
#   bash ~/.local/share/deposito/app/linux/desinstalar.sh

set -euo pipefail

NOMBRE="deposito"
DATOS="${XDG_DATA_HOME:-$HOME/.local/share}/$NOMBRE"
APP="$DATOS/app"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/$NOMBRE"
MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOARRANQUE="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
UNIDADES="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
SERVICIO="deposito.service"

echo "Desinstalo el programa del depósito de esta PC."

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now "$SERVICIO" >/dev/null 2>&1 || true
  systemctl --user disable --now deposito-actualizar.timer >/dev/null 2>&1 || true
fi
if [ -f "$APP/deposito.py" ] && command -v python3 >/dev/null 2>&1; then
  python3 "$APP/deposito.py" --detener >/dev/null 2>&1 || true
fi
rm -f "$UNIDADES/$SERVICIO" "$UNIDADES/deposito-actualizar.service" "$UNIDADES/deposito-actualizar.timer""$MENU/$NOMBRE.desktop" "$AUTOARRANQUE/$NOMBRE.desktop"
ESCRITORIO="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
for carpeta in "$ESCRITORIO" "$HOME/Escritorio" "$HOME/Desktop"; do
  if [ -n "$carpeta" ] && [ "$carpeta" != "$HOME" ]; then
    rm -f "$carpeta/$NOMBRE.desktop"
  fi
done
if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi
rm -rf "$APP"
echo "  ✔ Programa, íconos y servicio borrados."

r=""
read -r -p "  ¿Borro también la configuración (con la clave de Odoo) y los pedidos guardados? [s/N] " r || true
case "$r" in
  [sS]*) rm -rf "$CONFIG" "$DATOS"; echo "  ✔ Borrado todo." ;;
  *) echo "  Quedaron $CONFIG y $DATOS, por si se vuelve a instalar." ;;
esac
echo "  La clave del firmante quedó en /etc/deposito/ (sacarla: sudo rm -r /etc/deposito)."
echo "  Si la PC no lo va a usar más, revocá en Odoo la clave de API «PC Depósito»."
