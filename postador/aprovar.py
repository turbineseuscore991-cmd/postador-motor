"""
aprovar.py — Leva as aprovações do painel para a fila real, num comando só.

O painel roda no navegador e guarda as decisões no localStorage — que some se
você limpar o histórico, e que o robô não enxerga. O robô lê `posts/aprovado.json`
no GitHub. Este script é a ponte entre os dois.

    1. No painel, clique em "⬇ Exportar aprovados"  (baixa para Downloads)
    2. ./.venv/bin/python aprovar.py

Ele acha o arquivo em Downloads, junta com o que já estava na fila, mostra o que
mudou e sobe para o GitHub. A partir daí as decisões estão seguras: nem limpar o
navegador as apaga.

    ./.venv/bin/python aprovar.py --ver     # só mostra a fila, não muda nada
"""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from .projeto import raiz
RAIZ = raiz()
FILA = RAIZ / "posts" / "aprovado.json"
DOWNLOADS = Path.home() / "Downloads"


def carregar(caminho: Path) -> dict:
    if not caminho.exists():
        return {"posts": {}, "pedidos": []}
    d = json.loads(caminho.read_text(encoding="utf-8"))
    d.setdefault("posts", {})
    d.setdefault("pedidos", [])
    return d


def _cliente() -> str | None:
    try:
        import marca   # do cliente: a pasta de onde o comando foi chamado
        return getattr(marca, "CHAVE", None)
    except Exception:
        return None


def e_meu(caminho: Path) -> bool:
    """Export de outro cliente fica em Downloads, para o vigia dele.

    Um só vigia olha a pasta Downloads, e todo painel baixa para lá: sem esta
    checagem, aprovação do Bodes caía na fila do Arco Real (achei um L11 da
    Lastrom lá dentro em 05/12). Export antigo, sem "cliente", vale como antes.
    """
    try:
        d = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return False
    dono = d.get("cliente")
    return dono is None or dono == _cliente()


def achar_export() -> Path | None:
    """O mais recente aprovado*.json DESTE cliente em Downloads (o Chrome numera repetidos)."""
    achados = sorted((p for p in DOWNLOADS.glob("aprovado*.json") if e_meu(p)),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    return achados[0] if achados else None


def juntar(atual: dict, chegando: dict) -> list:
    """Junta as decisões que chegaram na fila. Devolve os ids que mudaram."""
    antes = dict(atual["posts"])
    atual["posts"].update(chegando.get("posts", {}))
    for p in chegando.get("pedidos", []) or []:
        if p not in atual["pedidos"]:
            atual["pedidos"].append(p)
    atual["atualizado_em"] = datetime.now().isoformat()
    return [pid for pid, v in chegando.get("posts", {}).items() if antes.get(pid) != v]


def gravar(fila: dict):
    FILA.parent.mkdir(parents=True, exist_ok=True)
    FILA.write_text(json.dumps(fila, ensure_ascii=False, indent=2), encoding="utf-8")


def enviar_ao_github() -> int:
    """Commit + push do aprovado.json. 0 = o robô já enxerga."""
    try:
        subprocess.run(["git", "add", "posts/aprovado.json"], cwd=RAIZ, check=True,
                       capture_output=True, timeout=60)
        r = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=RAIZ)
        if r.returncode != 0:
            subprocess.run(["git", "commit", "-q", "-m",
                            f'aprovacoes: {datetime.now():%d/%m %H:%M}'],
                           cwd=RAIZ, check=True, capture_output=True, timeout=60)
        # sem commit novo, ainda pode haver um antigo preso esperando envio
        r = subprocess.run(["git", "rev-list", "--count", "@{u}..HEAD"], cwd=RAIZ,
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip() == "0":
            print("   (nada mudou no arquivo — não precisou enviar)")
            return 0
        # o robô do GitHub grava "registro" a cada publicação: sem puxar antes,
        # o push é recusado e a aprovação fica presa só no Mac (05/12: n32)
        subprocess.run(["git", "pull", "--rebase", "--autostash", "-q"], cwd=RAIZ,
                       check=True, capture_output=True, timeout=180)
        subprocess.run(["git", "push", "-q"], cwd=RAIZ, check=True,
                       capture_output=True, timeout=180)
        print("🚀 Enviado ao GitHub — o robô já enxerga.")
        print("   Suas decisões estão seguras: limpar o navegador não as apaga.")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        print(f'\n⚠️  Gravei aqui, mas o envio ao GitHub falhou:')
        print(f'   {(e.stderr or b"").decode()[:200]}')
        print('   Rode à mão: git add posts/ && git commit -m aprovados && git push')
        return 1
    return 0


def nomes(plano_json: Path) -> dict:
    """id do post → 'POST 04 · sábado 01/08 às 11h'"""
    if not plano_json.exists():
        return {}
    fila = json.loads(plano_json.read_text(encoding="utf-8"))
    return {p["id"]: f'POST {i + 1:02d} · {p["dia_semana"]} {p["quando_br"]}'
            for i, p in enumerate(fila)}


def mostrar(fila: dict, rotulos: dict):
    posts = fila.get("posts", {})
    if not posts:
        print("  (fila vazia)")
        return
    for pid, v in sorted(posts.items(), key=lambda kv: rotulos.get(kv[0], kv[0])):
        marca = {"aprovado": "✅", "ajustar": "✏️"}.get(v.get("decisao"), "  ")
        print(f'  {marca} {rotulos.get(pid, pid)}')
    ok = sum(1 for v in posts.values() if v.get("decisao") == "aprovado")
    print(f'\n  {ok} aprovado(s) de {len(posts)} com decisão')
    if fila.get("pedidos"):
        print(f'\n  📋 {len(fila["pedidos"])} pedido(s) para eu executar:')
        for p in fila["pedidos"]:
            print(f'     · {p.get("descricao", p)}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ver", action="store_true", help="só mostra a fila atual")
    ap.add_argument("--sem-push", action="store_true", help="não envia ao GitHub")
    a = ap.parse_args()

    rotulos = nomes(RAIZ / "posts" / "plano.json")
    atual = carregar(FILA)

    if a.ver:
        print(f"\n📋 Fila atual ({FILA.relative_to(RAIZ)}):\n")
        mostrar(atual, rotulos)
        return 0

    novo = achar_export()
    if not novo:
        print("❌ Não achei nenhum aprovado.json na pasta Downloads.\n")
        print("   No painel, clique em '⬇ Exportar aprovados' primeiro.")
        print(f"   Procurei em: {DOWNLOADS}")
        return 1

    idade = datetime.now() - datetime.fromtimestamp(novo.stat().st_mtime)
    print(f"\n📥 Achei: {novo.name}  (exportado há {int(idade.total_seconds()//60)} min)\n")

    chegando = carregar(novo)
    mudou = juntar(atual, chegando)
    if not mudou:
        print("  Nada novo — a fila já estava em dia.")
    else:
        print("  Mudanças:")
        for pid in mudou:
            d = chegando["posts"][pid].get("decisao")
            marca = {"aprovado": "✅", "ajustar": "✏️"}.get(d, "  ")
            print(f'    {marca} {rotulos.get(pid, pid)}')

    gravar(atual)
    print(f"\n✅ Gravado em {FILA.relative_to(RAIZ)}")

    # guarda o export usado, para não reprocessar sem querer
    usados = RAIZ / "posts" / "_exports"
    usados.mkdir(exist_ok=True)
    shutil.move(str(novo), usados / f'{datetime.now():%Y%m%d-%H%M}-{novo.name}')

    if a.sem_push:
        print("   (--sem-push: não enviei ao GitHub)")
        return 0

    return enviar_ao_github()


if __name__ == "__main__":
    sys.exit(main())
