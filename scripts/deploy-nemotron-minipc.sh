#!/usr/bin/env bash
# Arandu STT — deploy experimental do backend Nemotron 3.5 PT-BR INT4 no mini PC.
#
# Uso (no mini PC, com o repositório clonado nesta branch):
#   sudo bash scripts/deploy-nemotron-minipc.sh [--check-only] [--dry-run]
#   sudo bash scripts/deploy-nemotron-minipc.sh --threads 2 --wyoming-bind 192.168.1.50
#   sudo bash scripts/deploy-nemotron-minipc.sh rollback
#   sudo bash scripts/deploy-nemotron-minipc.sh status
#
# O que o script faz:
#   1. Pre-flight: SO, CPU (AVX2 obrigatório; AVX-512/VNNI ausente é esperado
#      no i5-6500T), RAM, disco, Docker.
#   2. Build da imagem STT a partir do Dockerfile do módulo (sem o venv NeMo,
#      desnecessário para o backend INT4 — só ONNX Runtime).
#   3. Download + verificação do modelo Ottema (revisão pinada + SHA-256)
#      via model_catalog.install, dentro do volume de dados.
#   4. options.json experimental (stt_model=nemotron_ptbr_int4, RESIDENT,
#      warm-up no load) e unidade systemd com auto-restart.
#   5. Health check em http://127.0.0.1:11560/status (modelo carregado?).
#   6. Rollback: restaura options.json e imagem anteriores.
#
# NÃO testado contra hardware real (sem acesso ao mini PC neste ambiente);
# rode --check-only primeiro e revise a saída. Nada é exposto publicamente:
# o Wyoming escuta apenas no IP LAN informado (--wyoming-bind) e o
# diagnóstico só em localhost. Nenhuma credencial é usada ou gravada.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STT_DIR="$REPO_ROOT/arandu_stack/rootfs/modules/arandu_stt"
IMAGE="arandu-stt:nemotron-4.2.0"
PREV_IMAGE="arandu-stt:previous"
CONTAINER="arandu-stt-nemotron"
DATA_DIR="${ARANDU_DATA_DIR:-/var/lib/arandu-stt}"
SERVICE="arandu-stt-nemotron.service"
THREADS="${ARANDU_STT_THREADS:-2}"
WYOMING_BIND=""
DRY_RUN=0
CHECK_ONLY=0
ACTION="deploy"

log()  { echo "[deploy] $*"; }
warn() { echo "[deploy] AVISO: $*" >&2; }
die()  { echo "[deploy] ERRO: $*" >&2; exit 1; }
run()  { if [ "$DRY_RUN" = 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }

while [ $# -gt 0 ]; do
  case "$1" in
    --threads) THREADS="$2"; shift 2 ;;
    --wyoming-bind) WYOMING_BIND="$2"; shift 2 ;;
    --data-dir) DATA_DIR="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --check-only) CHECK_ONLY=1; shift ;;
    rollback|status) ACTION="$1"; shift ;;
    *) die "opção desconhecida: $1" ;;
  esac
done

[ "$THREADS" -ge 1 ] && [ "$THREADS" -le 4 ] || die "--threads precisa ser 1-4"

preflight() {
  log "Pre-flight no mini PC"
  [ -f /etc/os-release ] && . /etc/os-release && log "SO: ${PRETTY_NAME:-$ID}"
  command -v docker >/dev/null || die "Docker não encontrado; instale o Docker Engine primeiro"
  docker info >/dev/null 2>&1 || die "Docker não está rodando ou sem permissão (rode com sudo)"
  CPU_MODEL="$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | xargs)"
  log "CPU: $CPU_MODEL"
  grep -q avx2 /proc/cpuinfo || die "CPU sem AVX2 — o backend Nemotron INT4 exige AVX2"
  if grep -q avx512f /proc/cpuinfo; then log "AVX-512 presente (não é o i5-6500T alvo)"; else log "Sem AVX-512 (esperado no i5-6500T)"; fi
  if grep -qE 'avx_vnni|avx512_vnni' /proc/cpuinfo; then log "VNNI presente"; else log "Sem VNNI (esperado no i5-6500T)"; fi
  NPROC="$(nproc)"
  log "Núcleos: $NPROC (threads de inferência: $THREADS)"
  MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
  log "RAM total: ${MEM_MB} MiB"
  [ "$MEM_MB" -ge 4096 ] || warn "RAM < 4 GiB; o modelo usa ~0,9 GiB, mas TTS/wake word concorrem"
  FREE_MB="$(df --output=avail -m "$REPO_ROOT" | tail -1 | xargs)"
  log "Disco livre em $REPO_ROOT: ${FREE_MB} MiB"
  [ "$FREE_MB" -ge 4096 ] || die "Espaço insuficiente (mínimo 4 GiB livres: modelo 780 MB + imagem + staging)"
  [ -f "$STT_DIR/Dockerfile" ] || die "Dockerfile do STT não encontrado em $STT_DIR"
  [ -f "$STT_DIR/rootfs/src/arandu_stt/nemotron_ptbr_backend.py" ] || die "Backend Nemotron ausente — verifique se está na branch feat/nemotron-35-asr-ptbr"
  log "Pre-flight OK"
}

detect_lan_ip() {
  if [ -n "$WYOMING_BIND" ]; then echo "$WYOMING_BIND"; return; fi
  ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1
}

build_image() {
  log "Build da imagem $IMAGE (sem venv NeMo; só ONNX Runtime)"
  if docker image inspect "$IMAGE" >/dev/null 2>&1; then
    run docker tag "$IMAGE" "$PREV_IMAGE"
    log "Imagem anterior preservada como $PREV_IMAGE"
  fi
  run docker build --build-arg ENABLE_NEMOTRON_RUNTIME=0 --build-arg BUILD_VERSION=4.2.0 \
    -t "$IMAGE" -f "$STT_DIR/Dockerfile" "$STT_DIR"
}

install_model() {
  log "Download + verificação do modelo Ottema (780 MB, revisão pinada + SHA-256)"
  run mkdir -p "$DATA_DIR/models"
  run docker run --rm -v "$DATA_DIR:/data" "$IMAGE" python -c "
import sys; sys.path.insert(0, '/app')
from model_catalog import install
manifest = install('/data/models', 'nemotron_ptbr_int4')
print('modelo instalado:', manifest.get('repo'), manifest.get('revision'))
"
}

write_options() {
  run mkdir -p "$DATA_DIR"
  if [ -f "$DATA_DIR/options.json" ]; then
    run cp "$DATA_DIR/options.json" "$DATA_DIR/options.json.previous"
    run rm -f "$DATA_DIR/.nemotron_first_install"
    log "options.json anterior salvo em options.json.previous"
  else
    run touch "$DATA_DIR/.nemotron_first_install"
    log "primeira instalação registrada (.nemotron_first_install)"
  fi
  local tmp
  tmp="$(mktemp)"
  cat > "$tmp" <<EOF
{
  "stt_model": "nemotron_ptbr_int4",
  "model_variant": "adapted",
  "threads": $THREADS,
  "nemotron_chunk_ms": 560,
  "resident_policy": "RESIDENT",
  "auto_download": false,
  "padding_ms": 0,
  "profile": "full",
  "whisper_profile": "normalize_only",
  "lexical_enabled": true,
  "closed_vocabulary": true,
  "inventory_refresh_seconds": 60
}
EOF
  run mkdir -p "$DATA_DIR"
  run cp "$tmp" "$DATA_DIR/options.json"
  rm -f "$tmp"
  log "options.json experimental escrito (modelo residente, chunk 560 ms, threads $THREADS)"
}

write_service() {
  local lan_ip
  lan_ip="$(detect_lan_ip)"
  [ -n "$lan_ip" ] || die "não foi possível detectar o IP LAN; passe --wyoming-bind <ip>"
  log "Wyoming vai escutar em $lan_ip:10350 (somente LAN); diagnóstico em 127.0.0.1:11560"
  local unit="/etc/systemd/system/$SERVICE"
  if [ "$DRY_RUN" = 1 ]; then
    echo "[dry-run] escrever $unit (ExecStart: docker run --rm --name $CONTAINER ... -p $lan_ip:10350:10350 -p 127.0.0.1:11560:11560 -v $DATA_DIR:/data $IMAGE)"
    return
  fi
  cat > "$unit" <<EOF
[Unit]
Description=Arandu STT experimental — Nemotron 3.5 PT-BR INT4
After=docker.service network-online.target
Requires=docker.service
Wants=network-online.target

[Service]
Restart=always
RestartSec=10
ExecStartPre=-/usr/bin/docker rm -f $CONTAINER
ExecStart=/usr/bin/docker run --rm --name $CONTAINER \\
  -p $lan_ip:10350:10350 -p 127.0.0.1:11560:11560 \\
  -v $DATA_DIR:/data -e ARANDU_MODULE_DATA=/data $IMAGE
ExecStop=/usr/bin/docker stop -t 10 $CONTAINER

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now "$SERVICE"
  log "Serviço $SERVICE habilitado e iniciado"
}

health_check() {
  log "Health check (aguardando até 120 s pelo modelo residente)..."
  for _ in $(seq 1 24); do
    if curl -fsS -m 5 "http://127.0.0.1:11560/status" -o /tmp/arandu-stt-status.json 2>/dev/null; then
      python3 -c "
import json, sys
s = json.load(open('/tmp/arandu-stt-status.json'))
print('estado:', s.get('state'), '| modelo:', s.get('configured_model'), '| carregado:', s.get('model_loaded'), '| RSS MB:', s.get('process_rss_mb'))
sys.exit(0 if s.get('model_loaded') and s.get('state') == 'ready' else 1)
" && { log "STT pronto: Nemotron PT-BR INT4 residente"; return 0; }
    fi
    sleep 5
  done
  die "health check falhou; veja os logs: journalctl -u $SERVICE -n 100 / docker logs $CONTAINER"
}

do_status() {
  systemctl is-active --quiet "$SERVICE" && echo "serviço: ativo" || echo "serviço: inativo"
  docker ps --filter "name=$CONTAINER" --format '{{.Status}} {{.Image}}' || true
  curl -fsS -m 5 http://127.0.0.1:11560/status || echo "diagnóstico indisponível"
}

do_rollback() {
  log "Rollback para a configuração/imagem anterior"
  systemctl stop "$SERVICE" || true
  docker rm -f "$CONTAINER" || true
  local has_prev_options=0
  local has_prev_image=0
  if [ -f "$DATA_DIR/options.json.previous" ]; then
    cp "$DATA_DIR/options.json.previous" "$DATA_DIR/options.json"
    has_prev_options=1
    log "options.json anterior restaurado"
  elif [ -f "$DATA_DIR/.nemotron_first_install" ]; then
    rm -f "$DATA_DIR/options.json" "$DATA_DIR/.nemotron_first_install"
    log "primeira instalação revertida (options.json experimental removido)"
  else
    warn "sem options.json.previous; mantendo configuração atual"
  fi
  if docker image inspect "$PREV_IMAGE" >/dev/null 2>&1; then
    docker tag "$PREV_IMAGE" "$IMAGE"
    has_prev_image=1
    log "imagem anterior restaurada como $IMAGE"
  else
    warn "sem imagem anterior ($PREV_IMAGE); reinstale a versão estável pelo procedimento normal"
  fi
  if [ "$has_prev_options" = 1 ] || [ "$has_prev_image" = 1 ]; then
    systemctl start "$SERVICE" || warn "falha ao reiniciar $SERVICE; inicie manualmente"
    log "Rollback concluído — confirme no Home Assistant que o STT anterior responde"
  else
    systemctl disable "$SERVICE" >/dev/null 2>&1 || true
    log "Rollback de primeira instalação concluído — serviço $SERVICE parado e desabilitado"
  fi
}

case "$ACTION" in
  status) do_status ;;
  rollback) do_rollback ;;
  deploy)
    preflight
    [ "$CHECK_ONLY" = 1 ] && { log "check-only: nada mais a fazer"; exit 0; }
    build_image
    install_model
    write_options
    write_service
    health_check
    cat <<EOF

Próximos passos manuais:
  1. No Home Assistant, aponte a integração Wyoming para este mini PC:
     host $(detect_lan_ip), porta 10350 (a integração padrão continua
     apontando para o STT anterior até você trocar).
  2. Rode o benchmark no mini PC (ver NEMOTRON-3.5-PTBR-2026-12-07.md):
     docker exec $CONTAINER python /app/benchmarks/nemotron_bench.py \
       --samples /data/bench/samples.tsv --backends nemotron_ptbr_int4 orukeet_int8 \
       --models-root /data/models --threads 2 --out /data/bench/results.json
  3. Para voltar ao STT anterior: bash $0 rollback
EOF
    ;;
esac
