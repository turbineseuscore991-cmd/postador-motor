"""
vigia.py — Recolhe as aprovações do painel sozinho, sem você fazer nada.

O painel roda no navegador e o navegador não escreve em arquivo do projeto.
Então, a cada aprovação, ele baixa um `aprovado.json` na pasta Downloads.
Este vigia fica de olho nessa pasta, recolhe o arquivo, junta com a fila e
envia ao GitHub — onde o robô enxerga.

Resultado: você aprova no painel e acabou. Sem botão, sem comando, sem terminal.

    ./.venv/bin/python vigia.py            # roda até você fechar
    ./.venv/bin/python vigia.py --uma-vez  # recolhe uma vez e sai
    ./.venv/bin/python vigia.py --instalar # roda sozinho sempre que o Mac liga
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from .projeto import raiz
RAIZ = raiz()
sys.path.insert(0, str(RAIZ))

from . import aprovar, bot, despertador, recebedor  # noqa: E402

# O Python que está rodando ISTO, não um caminho fixo.
#
# Antes era RAIZ/.venv/bin/python — e esse caminho vive dentro de ~/Documents,
# que no Mac do Luiz é sincronizado pelo iCloud. Quando o launchd inicia o
# vigia fora da sessão gráfica, ler o pyvenv.cfg por ali falha com
# "OSError: [Errno 11] Resource deadlock avoided" ANTES de rodar uma linha de
# código nosso. O agente morria calado e o bot do Telegram passava dias
# respondendo só pela nuvem, de hora em hora.
#
# Ambiente Python não deve morar em pasta sincronizada. O do Arco Real foi
# para ~/.venvs/arcoreal.
PY = Path(sys.executable)
DOWNLOADS = Path.home() / "Downloads"
import marca   # do cliente

PLIST = (Path.home() / "Library" / "LaunchAgents"
         / f"{marca.AGENTE}.plist")
INTERVALO = 30


def tem_novidade() -> bool:
    # só o export DESTE cliente: o de outro fica lá para o vigia dele
    return any(aprovar.e_meu(p) for p in DOWNLOADS.glob("aprovado*.json"))


def recolher() -> bool:
    """Chama o aprovar.py, que já sabe juntar e enviar."""
    r = subprocess.run([str(PY), "aprovar.py"], cwd=RAIZ,
                       capture_output=True, text=True, timeout=300)
    saida = (r.stdout or "") + (r.stderr or "")
    if "Gravado em" in saida:
        for linha in saida.splitlines():
            if any(m in linha for m in ("✅", "✏️", "🚀", "⚠️")):
                print(f'  {linha.strip()}')
        return True
    return False


def receber_do_painel(dados: dict) -> int:
    """Grava a decisão que o painel mandou pela portinha, sem passar por arquivo,
    e envia ao GitHub na hora.

    Antes chamava o aprovar.py, que sem arquivo em Downloads respondia "não
    achei" e NÃO enviava — a portinha recebia e a aprovação morria no Mac.
    Qualquer falha aqui vira erro para o painel, que então cai no download:
    a aprovação nunca se perde, no pior caso chega pelo caminho antigo.
    """
    dono = dados.get("cliente")
    if dono and dono != marca.CHAVE:
        raise ValueError(f"aprovação do {dono} — este vigia é do {marca.CHAVE}")
    atual = aprovar.carregar(aprovar.FILA)
    mudou = aprovar.juntar(atual, {"posts": dados.get("posts", {}),
                                   "pedidos": dados.get("pedidos", [])})
    aprovar.gravar(atual)
    if mudou:
        print(f'  📥 painel: {len(mudou)} decisão(ões) — {", ".join(mudou[:6])}',
              flush=True)
    # envia mesmo sem mudança: pode haver commit antigo preso esperando push
    if aprovar.enviar_ao_github() != 0:
        raise RuntimeError("gravei no Mac, mas o GitHub recusou o envio")
    return len(mudou)


# O log vai para ~/Library/Logs, que é o lugar do macOS para isso.
#
# Antes ficava em vigia.log dentro da pasta do projeto, e isso QUEBROU o
# agente: o arquivo ganhou o atributo estendido `com.apple.macl` (a lista de
# controle da proteção de privacidade), o launchd não conseguiu mais abri-lo e
# passou a sair com EX_CONFIG antes de executar uma linha sequer. O sintoma
# era mudo — nenhum erro, nenhum log, e o bot do Telegram respondendo só pela
# nuvem, de hora em hora.
LOG = Path.home() / "Library" / "Logs" / f"{marca.CHAVE}-vigia.log"

LOG_MAX = 5_000_000        # 5 MB


def aparar_log():
    """Corta o log se passou do tamanho, guardando o FIM.

    O launchd escreve neste arquivo para sempre e ninguém limpa. Em 06/08 ele
    chegou a 141 MB de um erro repetido. Guardar o fim, não o começo: para
    diagnosticar, o que importa é o que aconteceu por último.
    """
    log = LOG
    try:
        if log.exists() and log.stat().st_size > LOG_MAX:
            fim = log.read_bytes()[-LOG_MAX // 2:]
            log.write_bytes("[log aparado — guardado o fim]\n".encode() + fim)
    except Exception:
        pass       # log grande incomoda, mas não pode derrubar o vigia


_falhas_seguidas = 0


def responder_telegram(espera=0):
    """Responde o que o Luiz perguntou no bot, no próprio processo.

    Antes disparava um `bot.py` novo a cada 5 segundos. O Telegram trava
    consultas simultâneas com o mesmo token, então elas se atropelavam e o bot
    parecia congelado — uma consulta chegou a levar 41 segundos para devolver
    "nada novo". Agora é uma escuta longa só, aqui dentro.

    Falha em série RECUA em vez de insistir. Sem isso uma queda de rede vira um
    erro por segundo: em 06/08 o vigia gravou 141 MB de "Resource deadlock
    avoided" até o launchd desistir dele, e o bot passou dias respondendo só
    pela nuvem, de hora em hora. Foi essa a lentidão que o Luiz notou.
    """
    global _falhas_seguidas
    try:
        n = bot.uma_rodada(espera=espera)
        if n:
            print(f'  💬 {n} recado(s) respondido(s)', flush=True)
        _falhas_seguidas = 0
    except Exception as e:
        _falhas_seguidas += 1
        # fala nas 3 primeiras e depois de 100 em 100: o log serve para
        # diagnosticar, não para encher o disco
        if _falhas_seguidas <= 3 or _falhas_seguidas % 100 == 0:
            print(f'  ❌ bot falhou ({_falhas_seguidas}×): '
                  f'{type(e).__name__}: {e}', flush=True)
        time.sleep(min(300, 5 * 2 ** min(_falhas_seguidas, 6)))


def instalar():
    """Registra no macOS para rodar sozinho, inclusive depois de reiniciar.

    Processo VIVO (`--escutar`) com KeepAlive, não um disparo a cada 30s: o
    modo anterior rodava, mas o bot do Telegram ficou mudo dois dias sem deixar
    rastro. Vivo, ele responde em segundos e o launchd reergue se morrer.
    """
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{marca.AGENTE}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{PY}</string>
    <string>{RAIZ / "vigia.py"}</string>
    <string>--escutar</string>
  </array>
  <key>KeepAlive</key><true/>
  <key>RunAtLoad</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>StandardOutPath</key><string>{LOG}</string>
  <key>StandardErrorPath</key><string>{LOG}</string>
  <key>WorkingDirectory</key><string>{RAIZ}</string>
</dict>
</plist>
""", encoding="utf-8")
    subprocess.run(["launchctl", "unload", str(PLIST)], capture_output=True)
    r = subprocess.run(["launchctl", "load", str(PLIST)], capture_output=True, text=True)
    if r.returncode:
        print(f"❌ Não consegui instalar: {r.stderr[:200]}")
        return 1
    print("✅ Vigia instalado.\n")
    print(f"   Confere a pasta Downloads a cada {INTERVALO} segundos e envia")
    print("   as aprovações ao GitHub sozinho — inclusive depois de reiniciar.")
    print("\n   Para desligar:  ./.venv/bin/python vigia.py --desinstalar")
    return 0


def desinstalar():
    subprocess.run(["launchctl", "unload", str(PLIST)], capture_output=True)
    PLIST.unlink(missing_ok=True)
    print("✅ Vigia desligado.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uma-vez", action="store_true")
    ap.add_argument("--escutar", action="store_true",
                    help="fica vivo, recolhendo e respondendo (modo do launchd)")
    ap.add_argument("--instalar", action="store_true")
    ap.add_argument("--desinstalar", action="store_true")
    a = ap.parse_args()

    if a.instalar:
        return instalar()
    if a.desinstalar:
        return desinstalar()

    if a.uma_vez:
        if tem_novidade():
            print(f'[{datetime.now():%d/%m %H:%M}] aprovação nova recolhida')
            recolher()
        responder_telegram()
        return 0

    aparar_log()
    print(f"👀 Vigiando {DOWNLOADS} e escutando o Telegram (Ctrl+C para parar)",
          flush=True)
    # a portinha do painel: aprovação chega direto, sem baixar arquivo
    recebedor.servir(receber_do_painel,
                     porta=getattr(marca, "PORTA", recebedor.PORTA))
    try:
        while True:
            if tem_novidade():
                print(f'[{datetime.now():%H:%M:%S}] recolhendo…', flush=True)
                recolher()
            # o cron do GitHub chega a dormir 19h; ver despertador.py
            despertador.talvez()
            # escuta longa: devolve assim que chegar recado, ou após 25s.
            # é ela que faz as vezes do sleep — sem espera cega no meio.
            responder_telegram(espera=25)
    except KeyboardInterrupt:
        print("\nparei.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
