#!/usr/bin/env bash
# Criptografa/descriptografa os arquivos de dados (AES-256 com chave derivada de DATA_KEY).
# Uso: DATA_KEY=... bash scripts/data_crypt.sh decrypt|encrypt
# No repositório só ficam os arquivos .enc; os .json existem apenas durante a execução.
set -euo pipefail
: "${DATA_KEY:?Falta o segredo DATA_KEY}"
cd "$(dirname "$0")/.."
mkdir -p data
FILES="state mod_history"
OPTS="-aes-256-cbc -pbkdf2 -iter 200000 -md sha256"

case "${1:-}" in
  decrypt)
    for f in $FILES; do
      [ -f "data/$f.enc" ] || continue
      rm -f "data/$f.json.tmp"
      # grava num arquivo temporário e só aceita se for JSON válido (chave errada = erro, nada é sobrescrito)
      openssl enc -d $OPTS -pass env:DATA_KEY -in "data/$f.enc" -out "data/$f.json.tmp" \
        || { rm -f "data/$f.json.tmp"; echo "Falha ao descriptografar (chave DATA_KEY errada?)"; exit 1; }
      python3 -c "import json,sys; json.load(open(sys.argv[1], encoding='utf-8'))" "data/$f.json.tmp" \
        || { rm -f "data/$f.json.tmp"; echo "Dados inválidos após descriptografar (chave DATA_KEY errada?)"; exit 1; }
      mv "data/$f.json.tmp" "data/$f.json"
      cp "data/$f.json" "data/$f.orig"
    done
    ;;
  encrypt)
    for f in $FILES; do
      [ -f "data/$f.json" ] || continue
      if [ ! -f "data/$f.enc" ] || [ ! -f "data/$f.orig" ] || ! cmp -s "data/$f.json" "data/$f.orig"; then
        openssl enc $OPTS -salt -pass env:DATA_KEY -in "data/$f.json" -out "data/$f.enc.tmp"
        mv "data/$f.enc.tmp" "data/$f.enc"
        echo "dados atualizados"
      fi
    done
    ;;
  *)
    echo "uso: DATA_KEY=... bash scripts/data_crypt.sh decrypt|encrypt"; exit 2 ;;
esac
