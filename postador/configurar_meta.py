"""
configurar_meta.py — Configura o acesso ao Instagram e ao Facebook.

Você cola o token UMA vez, aqui no terminal. O script faz o resto:

    · descobre o ID da Página do Facebook
    · descobre o ID da conta do Instagram ligada a ela
    · confere se o token tem todas as permissões necessárias
    · avisa quantos dias faltam para expirar
    · grava no .env
    · cadastra nos Secrets do GitHub (se o gh estiver instalado)

    ./.venv/bin/python configurar_meta.py

O token é digitado escondido e nunca aparece na tela nem no histórico do shell.
"""
import getpass
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests

from .projeto import raiz
RAIZ = raiz()
ENV = RAIZ / ".env"

try:
    from dotenv import load_dotenv
    load_dotenv(ENV)
except ImportError:
    pass

VERSAO = os.getenv("GRAPH_VERSION", "v25.0")
BASE = f"https://graph.facebook.com/{VERSAO}"

# O que cada rede exige. Separado de propósito: a lista era única e cobrava
# `pages_manage_posts` de todo mundo, inclusive de cliente que publica só no
# Instagram e nunca vai tocar na Página. O aviso assustava sem motivo — e
# aviso que se aprende a ignorar é pior que aviso nenhum.
PERM_BASE = ["pages_show_list", "pages_read_engagement"]
PERM_INSTAGRAM = ["instagram_basic", "instagram_content_publish"]
PERM_FACEBOOK = ["pages_manage_posts"]


def _permissoes_exigidas():
    """Só o que ESTE cliente precisa, conforme `marca.REDES`."""
    try:
        import marca
        redes = getattr(marca, "REDES", ("instagram", "facebook"))
    except Exception:
        redes = ("instagram", "facebook")
    lista = list(PERM_BASE)
    if "instagram" in redes:
        lista += PERM_INSTAGRAM
    if "facebook" in redes:
        lista += PERM_FACEBOOK
    return lista


PERMISSOES = PERM_BASE + PERM_INSTAGRAM + PERM_FACEBOOK


def api(caminho, token, **params):
    params["access_token"] = token
    r = requests.get(f"{BASE}/{caminho}", params=params, timeout=40)
    corpo = r.json()
    if "error" in corpo:
        raise SystemExit(f'\n❌ {corpo["error"].get("message")}\n')
    return corpo


def gravar_env(pares):
    linhas = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    for chave, valor in pares.items():
        nova = f"{chave}={valor}"
        for i, l in enumerate(linhas):
            if re.match(rf"^{chave}\s*=", l):
                linhas[i] = nova
                break
        else:
            linhas.append(nova)
    ENV.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def gh_secret(chave, valor):
    """Grava um Secret no repositório desta pasta. Devolve (ok, motivo).

    ⚠️ `gh secret set` SAI COM CÓDIGO 0 MESMO QUANDO FALHA. Numa pasta que
    não é repositório git ele imprime "failed to run git: fatal: not a git
    repository" na saída de erro e devolve 0 — e o script dizia "✅ Secrets
    cadastrados" para uma gravação que não aconteceu. Foi o que ocorreu com
    a Lastrom em 07/09/2026: o token nunca chegou ao GitHub, e só se
    descobriria no dia em que o robô não publicasse.
    """
    try:
        r = subprocess.run(["gh", "secret", "set", chave, "-b", valor],
                           capture_output=True, timeout=60, text=True)
        erro = (r.stderr or "").strip()
        if r.returncode != 0 or "failed" in erro.lower() or "error" in erro.lower():
            return False, erro.splitlines()[0][:120] if erro else "código != 0"
        return True, ""
    except Exception as e:
        return False, str(e)[:120]


# ⚠️ Este é o app do ARCO REAL, e ficava aqui como padrão fixo — o que
# fazia todo cliente novo tentar esticar o token com o app errado, e o erro
# só aparecia como "Não consegui esticar o token" sem dizer por quê.
#
# Agora cada cliente declara o seu em `marca.APP_ID`, ou o script pergunta.
# Não é segredo: o ID do app é público, quem não pode vazar é a chave.
APP_ID_PADRAO = "1026038863477791"


def _app_id():
    """De onde vem o ID do app, na ordem: .env, marca.py, pergunta."""
    v = os.getenv("META_APP_ID", "").strip()
    if v:
        return v
    try:
        import marca
        v = str(getattr(marca, "APP_ID", "")).strip()
        if v:
            return v
    except Exception:
        pass
    print("\n   O ID do app está em App settings → Basic, no topo.")
    v = input("   ID do app (Enter usa o do Arco Real): ").strip()
    return v or APP_ID_PADRAO


def trocar_por_longo(token_curto, app_id, app_secret):
    """Troca o token curto (1h) do Graph Explorer por um de longa duração.
    A partir dele, o token de Página vem SEM prazo de expiração."""
    r = requests.get(f"{BASE}/oauth/access_token", params={
        "grant_type": "fb_exchange_token",
        "client_id": app_id,
        "client_secret": app_secret,
        "fb_exchange_token": token_curto,
    }, timeout=40).json()
    if "access_token" not in r:
        raise SystemExit(f'\n❌ Não consegui esticar o token: '
                         f'{r.get("error", {}).get("message", r)}\n')
    return r["access_token"]


def main():
    print(__doc__.split("Você cola")[0])
    print("Cole o token que apareceu no Graph API Explorer (o curto, de 1h).")
    print("Ele não aparece enquanto você digita — cole e dê Enter.\n")
    # o App Secret pode já estar salvo no .env (via chave.py); senão, pergunta
    app_id = _app_id()
    app_secret = os.getenv("META_APP_SECRET", "").strip()
    try:
        token = getpass.getpass("Cole o TOKEN do Explorer: ").strip()
        if not token:
            raise SystemExit("Nada colado. Saindo.")
    except (EOFError, OSError):  # sem terminal interativo
        raise SystemExit("Rode este script direto no Terminal, não por pipe.")

    # Token de USUÁRIO DO SISTEMA (Business Suite → Usuários do sistema) já
    # nasce sem prazo e sem o vencimento de 90 dias do "acesso a dados" —
    # que derrubaria o Arco Real em 05/12/2026 às 20h11. Ele não passa pela
    # troca por token longo (não precisa e a Meta recusa); uso como veio.
    print("\n🔎 Que token é esse…")
    d0 = requests.get(f"{BASE}/debug_token",
                      params={"input_token": token, "access_token": token},
                      timeout=40).json().get("data", {})
    if d0.get("is_valid") and not d0.get("expires_at") \
            and not d0.get("data_access_expires_at"):
        print("   ✓ token permanente (usuário do sistema): não vence nunca")
    else:
        # só a troca por token longo precisa do App Secret: token de usuário
        # do sistema não passa por aqui, e o .env do Bodes nem tem o segredo
        if not app_secret:
            print("   (o App Secret está em App settings → Basic → botão Show)")
            try:
                app_secret = getpass.getpass("Cole o App Secret: ").strip()
            except (EOFError, OSError):
                raise SystemExit("Rode este script direto no Terminal, não por pipe.")
        if not app_secret:
            raise SystemExit("Sem o App Secret não dá para deixar o token permanente.")
        print("\n🔁 Esticando o token para não expirar…")
        token = trocar_por_longo(token, app_id, app_secret)
        print("   ✓ token de longa duração obtido")

    print("\n🔎 Conferindo o token…")
    debug = requests.get(f"{BASE}/debug_token",
                         params={"input_token": token, "access_token": token},
                         timeout=40).json().get("data", {})
    escopos = debug.get("scopes", [])
    exigidas = _permissoes_exigidas()
    faltando = [p for p in exigidas if p not in escopos]
    extras = [p for p in PERMISSOES if p not in exigidas and p not in escopos]
    if extras:
        print(f'   (não pedi {", ".join(extras)}: este cliente não publica '
              f'nessa rede)')
    if faltando:
        print(f'\n⚠️  Faltam permissões: {", ".join(faltando)}')
        print("   Volte no Graph API Explorer, marque essas e gere de novo.\n")
        if input("Continuar mesmo assim? [s/N] ").lower() != "s":
            return 1

    expira = debug.get("expires_at")
    if expira:
        dias = (datetime.fromtimestamp(expira) - datetime.now()).days
        print(f"   Token expira em {dias} dias.")
        if dias < 30:
            print("   ⚠️  Curto. Use o botão 'Extend Access Token' no Debugger.")
    else:
        print("   Token sem prazo (permanente de página).")
    acesso = debug.get("data_access_expires_at")
    if acesso:
        dias = (datetime.fromtimestamp(acesso) - datetime.now()).days
        print(f"   ⚠️  O ACESSO A DADOS vence em {dias} dias "
              f"({datetime.fromtimestamp(acesso):%d/%m/%Y}). Depois disso nada "
              f"publica. Para não vencer nunca: token de usuário do sistema.")

    print("\n🔎 Procurando a Página do Facebook…")
    paginas = api("me/accounts", token, fields="id,name,access_token").get("data", [])
    if not paginas:
        raise SystemExit("\n❌ Nenhuma Página encontrada. O token é de Página mesmo?\n")

    if len(paginas) == 1:
        pagina = paginas[0]
    else:
        for i, p in enumerate(paginas, 1):
            print(f'   {i}. {p["name"]}  ({p["id"]})')
        import marca as _m
        _nome = getattr(_m, "NOME", "o cliente")
        pagina = paginas[int(input(f"\nQual é a d{'a' if _nome[-1] in 'aA' else 'o'} "
                                   f"{_nome}? ").strip()) - 1]
    print(f'   ✓ {pagina["name"]} — {pagina["id"]}')

    # o token específico da Página é o que publica
    token_pagina = pagina.get("access_token", token)

    print("\n🔎 Procurando o Instagram ligado a ela…")
    liga = api(pagina["id"], token_pagina, fields="instagram_business_account")
    conta = liga.get("instagram_business_account")
    if not conta:
        raise SystemExit(
            "\n❌ Nenhuma conta do Instagram ligada a essa Página.\n"
            "   No app do Instagram: Configurações → Contas vinculadas → Facebook.\n"
            "   E confirme que a conta é Profissional, não pessoal.\n")

    perfil = api(conta["id"], token_pagina,
                 fields="username,followers_count,media_count")
    print(f'   ✓ @{perfil.get("username")} — '
          f'{perfil.get("followers_count", "?")} seguidores, '
          f'{perfil.get("media_count", "?")} publicações')

    # guarda os DOIS: se a Meta invalidar o token de página (acontece sem aviso),
    # o publicar.py deriva um novo a partir do token de usuário e o post sai
    gravar_env({"META_TOKEN": token_pagina,
                "META_USER_TOKEN": token,
                "IG_USER_ID": conta["id"],
                "FB_PAGE_ID": pagina["id"]})
    print("\n✅ Gravado no .env (token de página + de usuário, para recuperação)")

    if input("Cadastrar nos Secrets do GitHub também? [S/n] ").lower() != "n":
        resultados = [gh_secret("META_TOKEN", token_pagina),
                      gh_secret("META_USER_TOKEN", token),
                      gh_secret("IG_USER_ID", conta["id"]),
                      gh_secret("FB_PAGE_ID", pagina["id"])]
        falhas = [m for ok, m in resultados if not ok]
        if not falhas:
            print("✅ Secrets cadastrados")
        else:
            print(f"⚠️  NÃO cadastrei os Secrets: {falhas[0]}")
            print("   O token está no .env e funciona aqui na sua máquina,")
            print("   mas o robô do GitHub NÃO vai conseguir publicar.")
            print("   Esta pasta precisa ser um repositório com remoto no GitHub.")

    print("\n🎉 Pronto. Agora confirme com:")
    print("   ./.venv/bin/python publicar.py --conferir")
    return 0


if __name__ == "__main__":
    sys.exit(main())
