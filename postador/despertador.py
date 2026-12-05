"""
despertador.py — Acorda o robô do GitHub quando o cron dele dorme.

O MOTIVO, medido em 05/12/2026 no arcoreal-bot:

    01/12  08:54 UTC → 02/12 04:19 UTC   19h25 sem nenhuma rodada
    04/12  01:41 UTC → 05/12 15:05 UTC   13h24 sem nenhuma rodada

O cron do GitHub não é um relógio, é um pedido: em hora de pico ele atrasa
ou simplesmente não roda. O n11 (01/12 11h) caiu inteiro no primeiro vão e
foi marcado como perdido; o n28 (05/12 08h) caiu no segundo e só saiu
porque foi forçado à mão. Os dois estavam aprovados. O Luiz descobriu
olhando o perfil: "nunca mais entrou post do arco real".

Esticar a tolerância não resolve: post de "Bom dia" saindo às 20h é pior
que não sair — foi reclamação dele e é regra do `plano.validar()`.

O conserto é não depender só do cron. O vigia já roda o dia todo no Mac
(launchd, KeepAlive); a cada 5 minutos ele chama `talvez()`, que:

  1. lê, de cada cliente, plano, aprovações e publicados pelo GitHub
     (não pelo disco: a cópia local pode estar atrasada — já me enganou)
  2. vê se há post APROVADO, ainda não publicado, dentro da janela
  3. se houver, e o robô não rodou nos últimos 20 minutos nem está
     rodando agora, dispara `gh workflow run publicar.yml`

Só dispara quando há post para sair. Não é um cron paralelo: custa uma
rodada a mais por post atrasado, não 48 por dia — o plano grátis do
GitHub tem 2.000 minutos/mês e já usamos perto da metade.

Limite honesto: com o Mac dormindo ou desligado, o despertador também
dorme. Ele cobre o caso comum — Luiz trabalhando com o Mac ligado — e o
cron continua lá para o resto.
"""
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

from . import clientes

BRT = timezone(timedelta(hours=-3))

# As MESMAS regras de `publicar.py`. Mudou lá, mude aqui — senão o
# despertador acorda o robô para um post que o robô vai recusar.
ATRASO_TOLERADO = timedelta(hours=5)
ADIANTAMENTO = timedelta(minutes=20)
HORA_CEDO, HORA_TARDE = 6, 22

A_CADA = timedelta(minutes=5)       # de quanto em quanto o vigia olha
FOLGA = timedelta(minutes=20)       # rodada mais nova que isto basta

_ultima_olhada = None
_disparei = {}                      # repo -> quando disparei pela última vez


# O launchd não carrega o PATH do terminal: lá dentro "gh" não existe.
# Procuro nos lugares do Homebrew antes de desistir.
GH = (shutil.which("gh")
      or next((c for c in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")
               if shutil.os.path.exists(c)), "gh"))


def _gh(*args, timeout=30):
    r = subprocess.run([GH, *args], capture_output=True, text=True,
                       timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:200])
    return r.stdout


def _ler(repo, caminho):
    txt = _gh("api", f"repos/{repo}/contents/{caminho}",
              "-H", "Accept: application/vnd.github.raw")
    return json.loads(txt or "null")


def posts_na_hora(repo, agora):
    """IDs aprovados, não publicados, que o robô publicaria AGORA."""
    plano = _ler(repo, "posts/plano.json") or []
    aprov = (_ler(repo, "posts/aprovado.json") or {}).get("posts", {})
    feitos = _ler(repo, "posts/publicados.json") or {}
    if not (HORA_CEDO <= agora.hour < HORA_TARDE):
        return []
    saida = []
    for p in plano:
        pid = p.get("id")
        if not pid or pid in feitos:
            continue
        if aprov.get(pid, {}).get("decisao") != "aprovado":
            continue
        try:
            q = datetime.strptime(p["quando"], "%Y-%m-%d %H:%M").replace(tzinfo=BRT)
        except (KeyError, ValueError):
            continue
        if q - ADIANTAMENTO <= agora <= q + ATRASO_TOLERADO:
            saida.append(pid)
    return saida


def robo_acordado(repo, agora):
    """True se o robô rodou há pouco ou está rodando/na fila agora."""
    runs = json.loads(_gh("run", "list", "-R", repo, "--workflow", "publicar.yml",
                          "-L", "5", "--json", "status,createdAt"))
    for r in runs:
        if r["status"] in ("queued", "in_progress", "waiting", "pending", "requested"):
            return True
        criado = datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))
        if agora - criado < FOLGA:
            return True
    return False


def talvez(agora=None, simular=False):
    """Chamado pelo vigia a cada volta; só trabalha de 5 em 5 minutos.

    Devolve a lista do que fez, para log e teste. Nunca levanta exceção:
    o vigia também responde o Telegram e não pode morrer por causa disto.
    """
    global _ultima_olhada
    agora = agora or datetime.now(BRT)
    if not simular and _ultima_olhada and agora - _ultima_olhada < A_CADA:
        return []
    _ultima_olhada = agora
    feito = []
    for c in clientes.CLIENTES:
        repo = c.get("repo")
        if not repo:
            continue
        try:
            devidos = posts_na_hora(repo, agora)
            if not devidos:
                continue
            ultimo = _disparei.get(repo)
            if ultimo and agora - ultimo < FOLGA:
                continue
            if robo_acordado(repo, agora):
                continue
            msg = f"{c['nome']}: {', '.join(devidos)} na hora e o robô dormindo"
            if not simular:
                _gh("workflow", "run", "publicar.yml", "-R", repo)
                _disparei[repo] = agora
                print(f"[{agora:%d/%m %H:%M}] ⏰ acordei o robô — {msg}", flush=True)
            feito.append(msg)
        except Exception as e:      # rede, gh deslogado, JSON quebrado…
            print(f"[{agora:%d/%m %H:%M}] despertador: {c['nome']}: {e}", flush=True)
    return feito
