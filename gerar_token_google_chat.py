"""Gera credenciais OAuth locais exclusivas para as notificações/anexos do Google Chat.

Execute no Windows com:
    py -m pip install google-auth-oauthlib
    py gerar_token_google_chat.py

Selecione o JSON OAuth de um cliente do tipo "Aplicativo para computador".
O fluxo local abre o consentimento Google e retorna um refresh token somente
com os escopos do Chat. Não compartilhe o JSON nem o refresh token.
"""
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/chat.spaces.create",
    "https://www.googleapis.com/auth/chat.messages.create",
]


def escolher_arquivo_client():
    if len(sys.argv) > 1:
        return Path(sys.argv[1]).expanduser()

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        caminho = filedialog.askopenfilename(
            title="Selecione o JSON OAuth do Google Chat",
            filetypes=[("Arquivos JSON", "*.json"), ("Todos os arquivos", "*.*")],
        )
        root.destroy()
        if caminho:
            return Path(caminho)
    except Exception:
        pass

    caminho = input("Caminho completo do JSON OAuth baixado: ").strip().strip('"')
    return Path(caminho).expanduser()


def main():
    arquivo_json = escolher_arquivo_client()
    if not arquivo_json.is_file():
        raise SystemExit("Arquivo JSON não encontrado. Confira o caminho e tente novamente.")

    fluxo = InstalledAppFlow.from_client_secrets_file(str(arquivo_json), SCOPES)
    credenciais = fluxo.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent",
    )
    if not credenciais.refresh_token:
        raise SystemExit(
            "O Google não retornou refresh token. Revogue a autorização anterior do app "
            "em myaccount.google.com/permissions e execute novamente."
        )

    print(
        "\nCopie este bloco diretamente para os Secrets do app Streamlit. "
        "Não o envie por chat nem o coloque no GitHub:\n"
    )
    print("[google_chat_api]")
    print(f'client_id = "{credenciais.client_id}"')
    print(f'client_secret = "{credenciais.client_secret}"')
    print(f'refresh_token = "{credenciais.refresh_token}"')


if __name__ == "__main__":
    main()
