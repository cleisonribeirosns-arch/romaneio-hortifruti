"""Gera credenciais OAuth locais para permitir upload de anexos ao Drive do HortiControl.

Execute no Windows com:
    py -m pip install google-auth-oauthlib
    py gerar_token_google_drive.py
O script abre o navegador para autorização e imprime um bloco TOML para colar
nos Secrets privados do Streamlit. Nunca publique o arquivo JSON ou o refresh token.
"""
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/drive.file"]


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
            title="Selecione o JSON OAuth do Google Cloud",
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

    id_pasta = input("ID da pasta Fotos Romaneio e Troca no Drive: ").strip()
    if not id_pasta:
        raise SystemExit("O ID da pasta é obrigatório.")

    fluxo = InstalledAppFlow.from_client_secrets_file(str(arquivo_json), SCOPES)
    credenciais = fluxo.run_local_server(port=0, access_type="offline", prompt="consent")
    if not credenciais.refresh_token:
        raise SystemExit(
            "O Google não retornou refresh token. Revogue o acesso anterior do app em "
            "myaccount.google.com/permissions e execute novamente."
        )

    print("\nCopie o bloco abaixo para os Secrets do app Streamlit. "
          "Não o envie por chat nem o coloque no GitHub:\n")
    print("[google_drive]")
    print(f'client_id = "{credenciais.client_id}"')
    print(f'client_secret = "{credenciais.client_secret}"')
    print(f'refresh_token = "{credenciais.refresh_token}"')
    print(f'folder_id = "{id_pasta}"')


if __name__ == "__main__":
    main()
