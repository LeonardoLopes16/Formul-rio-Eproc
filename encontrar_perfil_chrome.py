"""
Script auxiliar para encontrar o caminho do perfil do Chrome
"""
from pathlib import Path
import os


def encontrar_perfis_chrome():
    """
    Encontra os perfis do Chrome instalados
    """
    print("Procurando perfis do Chrome...\n")
    
    # Caminhos comuns do Chrome no Windows
    caminhos_base = [
        Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data",
        Path.home() / "AppData" / "Roaming" / "Google" / "Chrome" / "User Data",
    ]
    
    perfis_encontrados = []
    
    for caminho_base in caminhos_base:
        if caminho_base.exists():
            print(f"✓ Perfil encontrado: {caminho_base}")
            perfis_encontrados.append(str(caminho_base))
            
            # Lista os perfis dentro do diretório
            perfis_dir = caminho_base / "Default"
            if perfis_dir.exists():
                print(f"  - Perfil padrão: {perfis_dir}")
            
            # Procura por outros perfis (Profile 1, Profile 2, etc.)
            for item in caminho_base.iterdir():
                if item.is_dir() and item.name.startswith("Profile"):
                    print(f"  - {item.name}: {item}")
        else:
            print(f"✗ Não encontrado: {caminho_base}")
    
    if not perfis_encontrados:
        print("\n⚠ Nenhum perfil do Chrome encontrado nos locais padrão.")
        print("\nVocê pode encontrar manualmente o perfil do Chrome:")
        print("1. Abra o Chrome")
        print("2. Digite na barra de endereço: chrome://version/")
        print("3. Procure por 'Caminho do perfil'")
    else:
        print(f"\n✓ Total de perfis encontrados: {len(perfis_encontrados)}")
        print("\nPara usar um perfil específico, edite eproc_browser.py e especifique:")
        print("abrir_eproc_com_perfil_chrome(url, user_data_dir='CAMINHO_AQUI')")
    
    return perfis_encontrados


if __name__ == "__main__":
    encontrar_perfis_chrome()

