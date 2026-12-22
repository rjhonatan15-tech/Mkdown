#!/bin/bash
# Doble clic en el Finder: elige la carpeta (solo la primera vez) y convierte sus PDF.
aqui="$(cd "$(dirname "$0")" && pwd)"
datos="$HOME/Library/Application Support/pdf-a-markdown"
recordada="$datos/carpeta.txt"
mkdir -p "$datos"

terminar() {
  echo
  read -r -p "Pulsa Intro para cerrar. " _
  exit "$1"
}

carpeta=""
[ -f "$recordada" ] && carpeta="$(cat "$recordada")"
if [ -d "$carpeta" ]; then
  respuesta="$(osascript - "$carpeta" <<'A'
on run argv
  try
    return button returned of (display dialog "Convertir los PDF de:" & return & (item 1 of argv) buttons {"Cancelar", "Elegir otra", "Convertir"} default button "Convertir" cancel button "Cancelar")
  on error number -128
    return "Cancelar"
  end try
end run
A
)"
  case "$respuesta" in
    Convertir) ;;
    "Elegir otra") carpeta="" ;;
    *) echo "Cancelado."; terminar 0 ;;
  esac
else
  carpeta=""
fi
if [ -z "$carpeta" ]; then
  carpeta="$(osascript -e 'POSIX path of (choose folder with prompt "Elige la carpeta donde están tus PDF")' 2>/dev/null)"
  [ -n "$carpeta" ] || { echo "No se eligió ninguna carpeta."; terminar 0; }
  printf '%s' "$carpeta" > "$recordada"
fi

entorno="$datos/entorno"
if ! "$entorno/bin/python" -c 'import pdfplumber' 2>/dev/null; then
  python=""
  for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    # Sin las herramientas de Apple, /usr/bin/python3 solo abre un aviso.
    [ "$p" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1 && continue
    if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
      python="$p"
      break
    fi
  done
  if [ -z "$python" ]; then
    echo "Falta Python. Se abrirá el instalador de Apple; al terminar, vuelve a hacer doble clic aquí."
    xcode-select --install
    terminar 1
  fi
  echo "Primera vez: preparando el conversor (necesita internet, solo ahora)…"
  if ! { "$python" -m venv --clear "$entorno" && "$entorno/bin/python" -m pip install -q --disable-pip-version-check 'pdfplumber>=0.11,<0.12'; }; then
    echo "No se pudo preparar el conversor. Revisa la conexión y vuelve a intentarlo."
    terminar 1
  fi
fi

"$entorno/bin/python" "$aqui/convertir.py" "$carpeta"
estado=$?
[ -d "${carpeta%/}/markdown" ] && open "${carpeta%/}/markdown"
terminar "$estado"
