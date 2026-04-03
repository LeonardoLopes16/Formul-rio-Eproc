# -*- coding: utf-8 -*-
"""
Script para abrir o site do eproc-TJSC
SOLUCAO DEFINITIVA: Usa o Chrome REAL do sistema via CDP

COMO FUNCIONA:
1. Abre o seu Chrome real (mesmo que voce usa manualmente)
2. Voce faz login/resolve captcha manualmente
3. Script assume o controle e faz a automacao

VANTAGENS:
- Mesmo navegador que voce usa manualmente
- Mesmo perfil, cookies, extensoes
- Mesmo fingerprint
- Cloudflare nao detecta porque E o seu Chrome real
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

from patchright.sync_api import sync_playwright
from pathlib import Path
from datetime import datetime
import time
import json
import os
import subprocess
import socket
import shutil
import pyautogui
import requests
from urllib.parse import urljoin, urlparse
import zipfile
import io
try:
    import fitz  # PyMuPDF - sempre importa como 'fitz'
    HAS_PYMUPDF = True
except ImportError:
    HAS_PYMUPDF = False
    print("  [!] PyMuPDF não encontrado. Instale com: pip install pymupdf")


def _stdin_interativo() -> bool:
    """False quando o script roda via Flask/subprocess sem TTY — input() travaria."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return False


def _usar_pyautogui_pdf_save() -> bool:
    """Salvar PDF com Ctrl+S via PyAutoGUI rouba foco global; só se EPROC_PDF_PYAUTOGUI=1."""
    return os.environ.get("EPROC_PDF_PYAUTOGUI", "").strip().lower() in ("1", "true", "yes", "sim")


def _chrome_verbose_stderr() -> bool:
    """Se True, o Chrome herda stderr (terminal enche de linhas os_crypt / DPAPI)."""
    return os.environ.get("EPROC_CHROME_VERBOSE", "").strip().lower() in ("1", "true", "yes", "sim")


def _encontrar_pagina_consulta_processos(browser, page_atual):
    """Retorna uma aba que parece ser a consulta de processos, ou None."""
    try:
        if browser and browser.contexts:
            for ctx in browser.contexts:
                for pg in ctx.pages:
                    try:
                        u = (pg.url or "").lower()
                        if "processo_consultar" in u or "pesquisa_processo" in u:
                            return pg
                        if pg.locator("form select").count() > 0:
                            return pg
                    except Exception:
                        continue
        u = (page_atual.url or "").lower()
        if "processo_consultar" in u or "pesquisa_processo" in u:
            return page_atual
        if page_atual.locator("form select").count() > 0:
            return page_atual
    except Exception:
        pass
    return None

def verificar_porta_em_uso(porta: int) -> bool:
    """Verifica se uma porta esta em uso (Chrome ja rodando)"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('127.0.0.1', porta)) == 0

def copiar_perfil_chrome(origem: Path, destino: Path):
    """Copia arquivos essenciais do perfil do Chrome para evitar lock"""
    # Arquivos/pastas essenciais para manter sessao
    itens_copiar = [
        "Default/Cookies",
        "Default/Login Data",
        "Default/Web Data",
        "Default/Preferences",
        "Default/Secure Preferences",
        "Default/Local Storage",
        "Default/Session Storage",
        "Default/IndexedDB",
        "Default/Extension Cookies",
        "Local State",
    ]
    
    # Cria diretorio destino
    destino.mkdir(parents=True, exist_ok=True)
    (destino / "Default").mkdir(exist_ok=True)
    
    for item in itens_copiar:
        src = origem / item
        dst = destino / item
        
        try:
            if src.exists():
                if src.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                elif src.is_dir():
                    if dst.exists():
                        shutil.rmtree(dst)
                    shutil.copytree(src, dst)
        except Exception as e:
            pass  # Ignora erros de copia

def eproc_pagina_indica_logado(page) -> bool:
    """Detecta painel logado (URL, h1 ou menu típico do eproc)."""
    try:
        url = page.url.lower()
        if any(x in url for x in ("painel", "adv_listar", "principal")):
            return True
        h1 = page.locator("h1").first
        if h1.count() > 0:
            try:
                if h1.is_visible():
                    t = h1.inner_text().lower()
                    if "painel" in t and "advogado" in t:
                        return True
            except Exception:
                pass
        if page.locator("span.menu-item-text:has-text('Consulta Processual')").count() > 0:
            return True
    except Exception:
        pass
    return False


def tentar_login_keycloak_eproc(
    page,
    usuario: str,
    senha: str,
    timeout_campos_ms: int = 120000,
    timeout_apos_envio_s: int = 180,
) -> bool:
    """
    Preenche o formulário Keycloak (#username, #password, #kc-login) e aguarda o painel.
    Retorna True se a sessão do eproc ficar disponível.
    """
    usuario = (usuario or "").strip()
    senha = (senha or "").strip()
    if not usuario or not senha:
        return False

    if eproc_pagina_indica_logado(page):
        print("  [v] Já logado no eproc (não foi necessário enviar o formulário).")
        return True

    try:
        print("  [>] Aguardando tela de login (usuário Keycloak)...")
        page.locator("#username").wait_for(state="visible", timeout=timeout_campos_ms)
    except Exception as e:
        print(f"  [!] Campo #username não apareceu: {e}")
        return eproc_pagina_indica_logado(page)

    if eproc_pagina_indica_logado(page):
        return True

    try:
        print("  [>] Preenchendo login e senha...")
        page.locator("#username").click()
        page.locator("#username").fill("")
        page.locator("#username").fill(usuario)
        time.sleep(0.2)
        page.locator("#password").click()
        page.locator("#password").fill("")
        page.locator("#password").fill(senha)
        time.sleep(0.3)
        page.locator("#kc-login").click()
        print("  [>] Formulário enviado (Entrar). Aguardando redirecionamento...")
    except Exception as e:
        print(f"  [!] Erro ao preencher ou clicar em Entrar: {e}")
        return False

    fim = time.time() + timeout_apos_envio_s
    while time.time() < fim:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        if eproc_pagina_indica_logado(page):
            print("  [OK] Login automático concluído.")
            return True
        time.sleep(2)

    print("  [!] Tempo esgotado após enviar login — verifique credenciais, 2FA ou captcha.")
    return False


def aguardar_painel_eproc_apos_login(page, browser, headless: bool, timeout_s: int = 600) -> bool:
    """
    Com janela: pede ENTER. Headless: polling em todas as abas até aparecer o painel.
    """
    def alguma_aba_logada() -> bool:
        try:
            if browser and browser.contexts:
                for ctx in browser.contexts:
                    for pg in ctx.pages:
                        try:
                            if eproc_pagina_indica_logado(pg):
                                return True
                        except Exception:
                            pass
        except Exception:
            pass
        try:
            return eproc_pagina_indica_logado(page)
        except Exception:
            return False

    if alguma_aba_logada():
        return True
    if headless or not _stdin_interativo():
        if not headless and not _stdin_interativo():
            print("  [i] Sem terminal interativo (ex.: automação pelo formulário web) — não é possível pausar com ENTER; aguardando o painel...")
        print(f"  [...] Aguardando painel do eproc (até {timeout_s}s)...")
        for _ in range(max(1, timeout_s // 2)):
            if alguma_aba_logada():
                print("  [OK] Painel detectado.")
                return True
            time.sleep(2)
        print("  [X] Timeout: painel não apareceu (use usuário/senha no JSON ou sessão no perfil).")
        return False
    input(">>> Pressione ENTER quando estiver LOGADO no eproc...")
    return True


def abrir_chrome_real_cdp(
    numero_oab: str = "",
    classe_processual: str = "",
    data_inicio: str = "",
    data_fim: str = "",
    autor: str = "",
    max_processos: int = 5000,
    usuario: str = "",
    senha: str = "",
    headless: bool = False,
    max_downloads: int = 5,
    delay_entre_processos: int = 15,
):
    """
    SOLUCAO DEFINITIVA: Usa o Chrome REAL do sistema!
    
    Esta funcao:
    1. Abre o SEU Chrome real (o mesmo que voce usa todo dia)
    2. Usa o SEU perfil com cookies, extensoes, conta Google
    3. Voce faz login manualmente (se precisar)
    4. Script conecta via CDP e assume o controle
    
    O Cloudflare NAO detecta porque:
    - E o seu Chrome real, nao um navegador de automacao
    - Mesmo fingerprint de sempre
    - Mesmos cookies, sessao, conta Google
    """
    
    # Encontra o Chrome no sistema
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe"),
    ]
    
    chrome_exe = None
    for path in chrome_paths:
        if Path(path).exists():
            chrome_exe = path
            break
    
    if not chrome_exe:
        print("[X] Chrome nao encontrado no sistema!")
        print("    Instale o Google Chrome e tente novamente.")
        return
    
    # Perfil original do Chrome
    perfil_original = Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data"
    
    # Perfil de trabalho (copia para evitar lock)
    perfil_trabalho = Path.home() / "AppData" / "Local" / "EprocBot_Chrome"
    
    porta_debug = 9222
    
    print("="*60)
    print("CHROME REAL - Solucao Definitiva Anti-Captcha")
    print("="*60)
    print(f"Chrome: {chrome_exe}")
    print(f"Perfil original: {perfil_original}")
    print(f"Perfil trabalho: {perfil_trabalho}")
    print(f"Porta CDP: {porta_debug}")
    print(f"Modo janela: {'HEADLESS (sem GUI)' if headless else 'visivel'}")
    print("="*60)
    
    # Porta 9222 livre vs Chrome já com CDP: em modo visível NÃO reutilizamos instância antiga
    # (muitas vezes headless), senão o usuário “desmarca headless” e não aparece janela nenhuma.
    porta_cdp_ativa = verificar_porta_em_uso(porta_debug)
    iniciar_chrome_novo = True
    if porta_cdp_ativa and headless:
        print("\n[OK] Chrome ja esta aberto com debug ativo!")
        print("[!] Aviso: o Chrome que já está na porta 9222 NÃO foi iniciado por este script.")
        print("    Para trocar headless/visível, feche o Chrome e rode de novo.")
        iniciar_chrome_novo = False
    elif porta_cdp_ativa and not headless:
        print("\n[!] Porta 9222 em uso — fechando Chrome para abrir de novo COM JANELA (login manual).")
        subprocess.run(
            ["taskkill", "/F", "/IM", "chrome.exe", "/T"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1)
        iniciar_chrome_novo = True

    if iniciar_chrome_novo:
        print("\n[!] Preparando Chrome...")
        
        # Mata processos do Chrome rapidamente
        subprocess.run(
            ["taskkill", "/F", "/IM", "chrome.exe", "/T"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        time.sleep(1)  # Reduzido de 3s para 1s
        
        # Copia perfil apenas se nao existir ou se for a primeira vez
        if not (perfil_trabalho / "Default" / "Preferences").exists():
            print("    Copiando sessao (primeira vez)...")
            try:
                copiar_perfil_chrome(perfil_original, perfil_trabalho)
            except:
                pass
        else:
            print("    Usando sessao existente")
        
        print("\n[>] Abrindo Chrome...")
        
        # Headless: só vale quando ESTE script inicia o Chrome (via linha de comando).
        # Alterar headless em launch_persistent_context de outras funções não afeta este fluxo CDP.
        args_chrome = [chrome_exe]
        if headless:
            args_chrome += [
                "--headless=new",
                "--disable-gpu",
                "--window-size=1920,1080",
                "--hide-scrollbars",
            ]
        args_chrome += [
            f"--user-data-dir={perfil_trabalho}",
            "--profile-directory=Default",
            f"--remote-debugging-port={porta_debug}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-translate",
            "--disable-extensions",
            "--disable-component-update",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
            "--disable-ipc-flooding-protection",
            "--password-store=basic",
            "--use-mock-keychain",
            "--disable-features=TranslateUI",
            "--metrics-recording-only",
            "https://eproc1g.tjsc.jus.br/eproc/",
        ]
        # Chrome escreve no stderr milhares de "Failed to decrypt" (os_crypt) quando o perfil
        # EprocBot_Chrome é cópia do perfil real: cookies/senhas usam DPAPI de outro contexto.
        # Isso não vem do Python; suprimimos stderr aqui para não poluir o terminal do Flask.
        popen_kw = {}
        if not _chrome_verbose_stderr():
            popen_kw["stdout"] = subprocess.DEVNULL
            popen_kw["stderr"] = subprocess.DEVNULL
        processo = subprocess.Popen(args_chrome, **popen_kw)

        if not _chrome_verbose_stderr():
            print("    [i] Stderr do Chrome oculto (evita spam DPAPI com perfil copiado).")
            print("        EPROC_CHROME_VERBOSE=1 para ver mensagens do Chrome.")
            print("        Se login/sessão falhar: feche o Chrome e apague a pasta EprocBot_Chrome para perfil limpo.")
        print("    [v] Chrome iniciado!")
        
        # Aguarda Chrome ficar pronto (verificacao rapida)
        conectado = False
        for i in range(20):  # Max 20 segundos
            time.sleep(0.5)  # Verifica a cada 0.5s
            if verificar_porta_em_uso(porta_debug):
                print(f"    [v] Pronto! ({(i+1)*0.5:.1f}s)")
                conectado = True
                break
        
        if not conectado:
            print("[X] Chrome nao iniciou. Tente novamente.")
            return
    
    # Conecta ao Chrome via CDP
    try:
        with sync_playwright() as p:
            print("\n[>] Conectando ao Chrome via CDP...")
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{porta_debug}")
            print("    [v] Conectado!")
            
            # Pega a pagina existente
            if browser.contexts and browser.contexts[0].pages:
                page = browser.contexts[0].pages[0]
                context = browser.contexts[0]
                print(f"    [v] Usando pagina: {page.url[:60]}...")
            else:
                print("[X] Nenhuma pagina encontrada no Chrome")
                return
            
            # Ignora dialogos automaticamente (evita erro de Protocol)
            page.on("dialog", lambda dialog: dialog.accept())

            usuario_l = (usuario or "").strip()
            senha_l = (senha or "").strip()

            if eproc_pagina_indica_logado(page):
                print("\n[v] Sessão já ativa (perfil/cookies) — painel detectado.")
            elif usuario_l and senha_l:
                print()
                print("=" * 60)
                print("[LOGIN] Credenciais recebidas — tentativa de login automático (Keycloak)")
                print("=" * 60)
                login_ok = tentar_login_keycloak_eproc(page, usuario_l, senha_l)
                if not login_ok:
                    print("\n[!] Login automático não confirmou o painel.")
                    if headless:
                        print("    Em headless não há como resolver captcha na tela; use sessão no perfil ou desative headless.")
                    if not aguardar_painel_eproc_apos_login(page, browser, headless):
                        return
            else:
                print()
                print("=" * 60)
                print("[USER] LOGIN NO EPROC")
                print("=" * 60)
                if headless:
                    print("Modo headless sem usuário/senha: aguardando painel (ex.: sessão já salva no perfil).")
                else:
                    print("1. Use a janela do Chrome que abriu")
                    print("2. Faça login; resolva captcha se aparecer")
                    print("3. Depois pressione ENTER aqui no terminal")
                    print("   (Ou informe usuário e senha no formulário para login automático.)")
                print("=" * 60)
                print()
                if not aguardar_painel_eproc_apos_login(page, browser, headless):
                    return
            print("\n[OK] Continuando automação...")
            
            # Atualiza referencia da pagina (pode ter mudado)
            try:
                if browser.contexts and browser.contexts[0].pages:
                    # Pega a pagina ativa (ultima)
                    pages = browser.contexts[0].pages
                    page = pages[-1] if pages else page
                    context = browser.contexts[0]
                    # Re-registra handler de dialog
                    page.on("dialog", lambda dialog: dialog.accept())
            except:
                pass
            
            print(f"    URL atual: {page.url}")
            
            time.sleep(2)
            
            # Navega para Consulta Processual
            print("\n[?] Navegando para Consulta Processual...")
            
            navegacao_ok = False
            try:
                # Aguarda menu carregar
                page.wait_for_load_state("networkidle", timeout=10000)
                time.sleep(1)
                
                # Tenta encontrar menu Consulta Processual
                print("    Procurando menu...")
                span_menu = page.locator("span.menu-item-text:has-text('Consulta Processual')")
                
                if span_menu.count() > 0:
                    print("    [v] Menu encontrado, clicando...")
                    menu = span_menu.locator("..")
                    menu.click()
                    time.sleep(1)
                    print("    [v] Menu Consulta Processual expandido")
                else:
                    print("    [!] Menu nao encontrado por span, tentando link direto...")
                    # Tenta clicar direto no link
                    link_consulta = page.locator("a:has-text('Consulta Processual')")
                    if link_consulta.count() > 0:
                        link_consulta.first.click()
                        time.sleep(1)
                
                # Clica em Consultar Processos
                print("    Procurando 'Consultar Processos'...")
                span_consultar = page.locator("span.menu-item-text:has-text('Consultar Processos')")
                
                if span_consultar.count() > 0:
                    print("    [v] Submenu encontrado, clicando...")
                    link = span_consultar.locator("..")
                    link.click()
                    page.wait_for_load_state("networkidle", timeout=30000)
                    time.sleep(2)
                    print("    [v] Pagina de consulta carregada")
                    navegacao_ok = True
                else:
                    # Tenta link direto
                    print("    [!] Submenu nao encontrado, tentando link direto...")
                    link_proc = page.locator("a:has-text('Consultar Processos')")
                    if link_proc.count() > 0:
                        link_proc.first.click()
                        page.wait_for_load_state("networkidle", timeout=30000)
                        time.sleep(2)
                        navegacao_ok = True
                    else:
                        # Tenta por href
                        link_href = page.locator("a[href*='processo_consultar']")
                        if link_href.count() > 0:
                            link_href.first.click()
                            page.wait_for_load_state("networkidle", timeout=30000)
                            time.sleep(2)
                            navegacao_ok = True
                            
            except Exception as e:
                print(f"    [!] Erro na navegacao: {e}")
            
            print(f"    URL apos navegacao: {page.url}")
            
            if not navegacao_ok:
                print("\n[!] Navegacao pode ter falhado.")
                print("    Verifique se voce esta logado e tente novamente.")
                print("    Ou navegue manualmente para 'Consulta Processual' -> 'Consultar Processos'")
                pg_cons = _encontrar_pagina_consulta_processos(browser, page)
                if pg_cons is not None:
                    page = pg_cons
                    print("  [OK] Página de consulta já detectada em uma aba.")
                elif _stdin_interativo() and not headless:
                    input("\n>>> Pressione ENTER quando estiver na pagina de consulta...")
                else:
                    print("\n[i] Sem ENTER (execução pelo servidor): aguardando até 10 min a página de consulta...")
                    for _ in range(300):
                        pg_cons = _encontrar_pagina_consulta_processos(browser, page)
                        if pg_cons is not None:
                            page = pg_cons
                            print("  [OK] Página de consulta detectada.")
                            break
                        time.sleep(2)
            
            # Preenche formulario
            print("\n[FORM] Preenchendo formulario...")
            preencher_formulario_consulta(page, numero_oab, classe_processual)
            
            time.sleep(3)
            
            # Filtra e processa
            if data_inicio or data_fim or autor:
                print(f"\n[?] Filtrando processos...")
                if data_inicio and data_fim:
                    print(f"    [DATE] {data_inicio} ate {data_fim}")
                if autor:
                    print(f"    [USER] Autor: {autor}")
                print(f"    [DL] Limite de downloads: {max_downloads} (delay {delay_entre_processos}s entre cada)")
                
                filtrar_e_clicar_processo(
                    page, context, data_inicio, data_fim, autor,
                    max_processos, max_downloads, delay_entre_processos,
                )
            
            print("\n[OK] Automacao concluida!")
            print("[...] Chrome permanece aberto. Use normalmente ou Ctrl+C para sair.")
            
            # Mantem rodando
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\n[STOP] Script encerrado. Chrome continua aberto.")
                
    except Exception as e:
        print(f"\n[X] Erro: {e}")
        import traceback
        traceback.print_exc()

def abrir_eproc_patchright(
    numero_oab: str = "",
    classe_processual: str = "",
    data_inicio: str = "",
    data_fim: str = "",
    autor: str = "",
    max_processos: int = 10
):
    """
    [>] SOLUÇÃO ANTI-CAPTCHA com Patchright!
    
    Usa o Patchright (versão patched do Playwright) que:
    - Remove leaks de detecção automaticamente
    - Passa Cloudflare, Kasada, Akamai, Datadome
    - É drop-in replacement do Playwright
    
    Best practice: usa channel="chrome" + perfil persistente
    """
    
    # Caminho do perfil do Chrome (usa o perfil real do usuário)
    user_data_dir = str(Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data" / "EprocBot")
    
    print("="*60)
    print("[PATCHRIGHT] - Automacao Undetected")
    print("="*60)
    print(f"Perfil: {user_data_dir}")
    print()
    
    try:
        with sync_playwright() as p:
            print("[NET] Abrindo Chrome com Patchright...")
            
            # Best practice do Patchright:
            # - channel="chrome" usa o Chrome real instalado
            # - headless=False é obrigatório para evitar detecção
            # - no_viewport=True evita fingerprint de viewport
            # - NÃO adicionar user_agent ou headers customizados
            context = p.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                channel="chrome",
                headless=True,
                no_viewport=True,
                args=[
                    "--start-maximized",
                ],
                ignore_default_args=[
                    "--enable-automation",  # Remove flag de automação
                ],
            )
            
            print("   [v] Chrome iniciado com Patchright!")
            
            # Pega ou cria a página
            if context.pages:
                page = context.pages[0]
            else:
                page = context.new_page()
            
            # Navega para o eproc
            print("\n[NET] Navegando para eproc...")
            page.goto("https://eproc1g.tjsc.jus.br/eproc/", wait_until="networkidle", timeout=60000)
            time.sleep(2)
            
            # Verifica se já está logado
            print("\n[?] Verificando status de login...")
            
            ja_logado = False
            try:
                # Verifica se tem "Painel do Advogado" ou similar
                h1 = page.locator("h1").first
                if h1.count() > 0 and h1.is_visible():
                    texto = h1.inner_text().lower()
                    if "painel" in texto:
                        print(f"   [v] Já logado: '{h1.inner_text()}'")
                        ja_logado = True
            except:
                pass
            
            if not ja_logado:
                print("\n" + "="*60)
                print("[USER] FAÇA O LOGIN NO NAVEGADOR")
                print("   O script aguardará você fazer login...")
                print("="*60)
                
                # Aguarda o login (detecta "Painel do Advogado")
                max_tentativas = 120  # 10 minutos
                
                for tentativa in range(max_tentativas):
                    try:
                        url_atual = page.url
                        
                        # Verifica h1
                        try:
                            h1 = page.locator("h1").first
                            if h1.count() > 0 and h1.is_visible():
                                texto = h1.inner_text().lower()
                                if "painel" in texto and "advogado" in texto:
                                    print(f"\n[OK] Login detectado: '{h1.inner_text()}'")
                                    ja_logado = True
                                    break
                        except:
                            pass
                        
                        # Verifica URL
                        if "painel" in url_atual.lower() or "adv_listar" in url_atual.lower():
                            print(f"\n[OK] Login detectado pela URL!")
                            ja_logado = True
                            break
                        
                        if tentativa % 12 == 0:
                            print(f"   Aguardando login... ({tentativa * 5}s)")
                        
                        time.sleep(5)
                        
                    except Exception as e:
                        time.sleep(5)
                
                if not ja_logado:
                    print("\n[!] Timeout aguardando login. Continuando mesmo assim...")
            
            time.sleep(2)
            
            # Navega para Consulta Processual
            print("\n[?] Navegando para Consulta Processual...")
            
            try:
                # Clica em Consulta Processual
                span_menu = page.locator("span.menu-item-text:has-text('Consulta Processual')")
                if span_menu.count() > 0:
                    menu = span_menu.locator("..")
                    menu.click()
                    time.sleep(1)
                
                # Clica em Consultar Processos
                span_consultar = page.locator("span.menu-item-text:has-text('Consultar Processos')")
                if span_consultar.count() > 0:
                    link = span_consultar.locator("..")
                    link.click()
                    page.wait_for_load_state("networkidle", timeout=30000)
                    time.sleep(2)
                    print("   [v] Página de consulta carregada")
            except Exception as e:
                print(f"   [!] Erro na navegação: {e}")
            
            # Preenche o formulário
            print("\n[FORM] Preenchendo formulário...")
            preencher_formulario_consulta(page, numero_oab, classe_processual)
            
            time.sleep(3)
            
            # Filtra e processa
            if data_inicio or data_fim or autor:
                print(f"\n[?] Procurando processos...")
                if data_inicio and data_fim:
                    print(f"   [DATE] Data: {data_inicio} até {data_fim}")
                if autor:
                    print(f"   [USER] Autor: {autor}")
                
                filtrar_e_clicar_processo(page, context, data_inicio, data_fim, autor, max_processos)
            
            print("\n[OK] Processo concluído!")
            print("[...] Navegador permanecerá aberto. Feche manualmente ou Ctrl+C.")
            
            # Mantém o script rodando
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\n[STOP] Encerrando...")
            
            context.close()
                
    except Exception as e:
        print(f"\n[X] Erro: {e}")
        import traceback
        traceback.print_exc()

def abrir_eproc_com_login_manual_e_consultar(
    url_consulta: str,
    numero_oab: str = "",
    classe_processual: str = "",
    url_login: str = "https://eproc1g.tjsc.jus.br/eproc/",
    data_inicio: str = "",
    data_fim: str = "",
    autor: str = "",
    max_processos: int = 10
):
    """
    [!] FUNÇÃO LEGADA - Use abrir_eproc_patchright() para melhor resultado!
    
    Aguarda encontrar "Painel do Advogado" e então executa a busca automaticamente
    """
    try:
        print("[>] Iniciando Patchright...")
        with sync_playwright() as p:
            print("[v] Patchright iniciado")
            
            # Patchright já aplica anti-detecção automaticamente!
            # Apenas abrir com channel="chrome" + headless=False
            print("[NET] Abrindo Chrome com Patchright (undetected)...")
            browser = p.chromium.launch(
                channel="chrome",
                headless=True,
            )
            print("   [v] Navegador iniciado")
            
            # Contexto simples - Patchright já cuida da detecção
            context = browser.new_context(
                locale="pt-BR",
                timezone_id="America/Sao_Paulo",
            )
            page = context.new_page()
            
            print("   [v] Página criada (Patchright anti-detecção ativo)")
            
            # Navega para a página do eproc SC
            print("[NET] Navegando para eproc SC...")
            page.goto("https://eproc1g.tjsc.jus.br/eproc/", wait_until="domcontentloaded", timeout=60000)
            print("   [v] Página carregada")
            
            print("[v] Navegador pronto - aguardando login...")
            
            # Aguarda encontrar "Painel do Advogado" (usuário deve fazer login manualmente)
            print("\n" + "="*60)
            print("[USER] FAÇA O LOGIN MANUALMENTE NO NAVEGADOR")
            print("="*60)
            print("[...] Aguardando encontrar 'Painel do Advogado'...")
            print("[i] O script continuará automaticamente quando encontrar o h1")
            print("="*60 + "\n")
            
            # Aguarda até encontrar o h1 "Painel do advogado" com verificação periódica
            h1_encontrado = False
            max_tentativas = 120  # 10 minutos (120 * 5 segundos)
            tentativa_atual = 0
            
            print("[?] Procurando por 'Painel do Advogado'...")
            print("   (Verificando a cada 5 segundos)")
            
            while not h1_encontrado and tentativa_atual < max_tentativas:
                try:
                    # Verifica a URL atual
                    url_atual = page.url
                    if tentativa_atual % 12 == 0:  # A cada 1 minuto
                        print(f"   URL atual: {url_atual}")
                    
                    # Estratégia 1: Procura h1 com texto exato
                    try:
                        h1 = page.locator("h1").first
                        if h1.count() > 0 and h1.is_visible():
                            texto_h1 = h1.inner_text().strip()
                            texto_lower = texto_h1.lower()
                            
                            if "painel" in texto_lower and "advogado" in texto_lower:
                                print(f"[OK] H1 encontrado: '{texto_h1}' - Login realizado!")
                                h1_encontrado = True
                                break
                    except:
                        pass
                    
                    # Estratégia 2: Procura por texto "Painel" e depois verifica se tem "Advogado" próximo
                    try:
                        elementos_painel = page.locator("text=Painel")
                        if elementos_painel.count() > 0:
                            for i in range(min(elementos_painel.count(), 5)):  # Verifica os primeiros 5
                                try:
                                    elem = elementos_painel.nth(i)
                                    if elem.is_visible():
                                        texto_completo = elem.inner_text().lower()
                                        if "advogado" in texto_completo:
                                            print(f"[OK] Texto 'Painel do Advogado' encontrado! Login realizado!")
                                            h1_encontrado = True
                                            break
                                except:
                                    continue
                            if h1_encontrado:
                                break
                    except:
                        pass
                    
                    # Estratégia 3: Verifica se a URL indica que está logado
                    if "painel" in url_atual.lower() or "principal" in url_atual.lower() or "adv_listar" in url_atual.lower():
                        print(f"[OK] URL indica que está logado: {url_atual}")
                        print("   Continuando mesmo sem encontrar h1...")
                        h1_encontrado = True
                        break
                    
                    # Estratégia 4: Procura qualquer elemento visível com texto contendo ambas palavras
                    try:
                        # Procura por "Painel" e verifica contexto
                        todos_elementos = page.locator("body *")
                        # Simplifica: se encontrar menu ou elementos típicos do painel
                        menu_items = page.locator("a.menu-item-text, span.menu-item-text")
                        if menu_items.count() > 0:
                            # Se há itens de menu, provavelmente está logado
                            print("[OK] Elementos de menu encontrados - assumindo que está logado")
                            h1_encontrado = True
                            break
                    except:
                        pass
                    
                    tentativa_atual += 1
                    if tentativa_atual < max_tentativas:
                        time.sleep(5)  # Aguarda 5 segundos antes de tentar novamente
                    
                except Exception as e:
                    if tentativa_atual % 12 == 0:  # Log a cada minuto
                        print(f"   [!] Erro na verificação: {e}")
                    tentativa_atual += 1
                    time.sleep(5)
            
            if not h1_encontrado:
                print("[!] Não foi possível encontrar 'Painel do Advogado' após 10 minutos")
                print("[i] Continuando automaticamente...")
                print(f"   URL atual: {page.url}")
            
            print("[...] Aguardando 3 segundos para garantir que a página carregou completamente...")
            time.sleep(3)
            
            # Primeiro expande o menu "Consulta Processual", depois clica em "Consultar Processos"
            print(f"\n[?] Expandindo menu 'Consulta Processual'...")
            
            try:
                # Aguarda a página carregar completamente
                page.wait_for_load_state("networkidle", timeout=60000)
                time.sleep(2)
                
                # PASSO 1: Encontra e clica em "Consulta Processual" para expandir o menu
                menu_consulta_processual = None
                menu_expandido = False
                
                # Estratégias para encontrar "Consulta Processual"
                try:
                    print("   -> Procurando menu 'Consulta Processual'...")
                    
                    # Estratégia 1 (Principal): Por span com classe menu-item-text
                    try:
                        span_menu = page.locator("span.menu-item-text:has-text('Consulta Processual')")
                        span_menu.wait_for(state="visible", timeout=10000)
                        menu_consulta_processual = span_menu.locator("..")  # Pega o elemento pai (o <a>)
                        print("   [v] Menu 'Consulta Processual' encontrado via span")
                    except:
                        # Estratégia 2: Por texto
                        try:
                            menu_consulta_processual = page.locator("a:has-text('Consulta Processual')")
                            menu_consulta_processual.wait_for(state="visible", timeout=10000)
                            print("   [v] Menu 'Consulta Processual' encontrado por texto")
                        except:
                            # Estratégia 3: Por aria-label
                            try:
                                menu_consulta_processual = page.locator("a[aria-label='Consulta Processual']")
                                menu_consulta_processual.wait_for(state="visible", timeout=10000)
                                print("   [v] Menu 'Consulta Processual' encontrado por aria-label")
                            except:
                                # Estratégia 4: Por data-target
                                try:
                                    menu_consulta_processual = page.locator("a[data-target='#menu-ul-3']")
                                    menu_consulta_processual.wait_for(state="visible", timeout=10000)
                                    print("   [v] Menu 'Consulta Processual' encontrado por data-target")
                                except:
                                    pass
                    
                    if menu_consulta_processual is None:
                        raise Exception("Menu 'Consulta Processual' não encontrado")
                    
                    # Verifica se o menu já está expandido (verifica se tem classe "collapsed")
                    try:
                        classes = menu_consulta_processual.get_attribute("class")
                        if classes and "collapsed" in classes:
                            print("   -> Menu está colapsado, clicando para expandir...")
                            menu_consulta_processual.click()
                            print("   [v] Clique realizado no menu 'Consulta Processual'")
                            time.sleep(1)  # Aguarda o menu expandir
                            menu_expandido = True
                        else:
                            print("   [v] Menu 'Consulta Processual' já está expandido")
                            menu_expandido = True
                    except:
                        # Se não conseguir verificar, tenta clicar mesmo assim
                        print("   -> Clicando no menu 'Consulta Processual'...")
                        menu_consulta_processual.click()
                        print("   [v] Clique realizado")
                        time.sleep(1)
                        menu_expandido = True
                    
                except Exception as e:
                    print(f"   [!] Erro ao expandir menu 'Consulta Processual': {e}")
                    print("   [i] Tentando continuar mesmo assim...")
                
                # PASSO 2: Agora procura e clica em "Consultar Processos" dentro do menu expandido
                if menu_expandido:
                    print("\n   [?] Procurando link 'Consultar Processos' no menu expandido...")
                    time.sleep(1)  # Aguarda um pouco mais para garantir que o menu expandiu
                else:
                    print("\n   [?] Procurando link 'Consultar Processos'...")
                
                link_encontrado = False
                link_menu = None
                
                # Estratégia 1 (Principal): Procura pelo span com classe menu-item-text
                try:
                    print("      Tentando encontrar via span 'menu-item-text'...")
                    span_menu = page.locator("span.menu-item-text:has-text('Consultar Processos')")
                    span_menu.wait_for(state="visible", timeout=10000)
                    link_menu = span_menu.locator("..")  # Pega o elemento pai (o <a>)
                    print("      [v] Link encontrado via span")
                    link_encontrado = True
                except:
                    # Estratégia 2: Procura pelo texto "Consultar Processos"
                    try:
                        print("      Tentando encontrar por texto 'Consultar Processos'...")
                        link_menu = page.locator("a:has-text('Consultar Processos')")
                        link_menu.wait_for(state="visible", timeout=10000)
                        print("      [v] Link encontrado por texto")
                        link_encontrado = True
                    except:
                        # Estratégia 3: Procura pelo href que contém processo_consultar
                        try:
                            print("      Tentando encontrar por href 'processo_consultar'...")
                            link_menu = page.locator("a[href*='processo_consultar']")
                            link_menu.wait_for(state="visible", timeout=10000)
                            print("      [v] Link encontrado por href")
                            link_encontrado = True
                        except:
                            # Estratégia 4: Procura qualquer link com aria-label
                            try:
                                print("      Tentando encontrar por aria-label...")
                                link_menu = page.locator("a[aria-label='Consultar Processos']")
                                link_menu.wait_for(state="visible", timeout=10000)
                                print("      [v] Link encontrado por aria-label")
                                link_encontrado = True
                            except:
                                pass
                
                if not link_encontrado or link_menu is None:
                    raise Exception("Link 'Consultar Processos' não encontrado no menu")
                
                # Clica no link
                print("   -> Clicando no link 'Consultar Processos'...")
                link_menu.click()
                print("   [v] Clique realizado em 'Consultar Processos'")
                
                # Aguarda a navegação
                page.wait_for_load_state("networkidle", timeout=60000)
                time.sleep(3)
                
                # Verifica se navegou para a página correta
                url_atual = page.url
                print(f"   URL atual: {url_atual}")
                
                if "processo_consultar" in url_atual.lower() or "pesquisa_processo" in url_atual.lower():
                    print("[v] Página de consulta carregada corretamente!")
                else:
                    print(f"[!] URL diferente do esperado: {url_atual}")
                    print("[i] Continuando mesmo assim...")
                
            except Exception as e:
                print(f"[!] Erro ao clicar no menu: {e}")
                print("[i] Tentando navegar pela URL como fallback...")
                try:
                    page.goto(url_consulta, wait_until="networkidle", timeout=60000)
                    time.sleep(3)
                    print("[v] Navegação via URL realizada")
                except Exception as e2:
                    print(f"[!] Erro ao navegar pela URL também: {e2}")
                    print("[i] Continuando automaticamente...")
            
            time.sleep(2)  # Aguarda renderização completa
            
            # Preenche o formulário
            print("[FORM] Iniciando preenchimento do formulário...")
            preencher_formulario_consulta(page, numero_oab, classe_processual)
            
            # Aguarda a tabela carregar
            print("\n[...] Aguardando tabela de resultados carregar...")
            time.sleep(3)
            
            # Filtra e clica no processo que corresponde aos critérios
            if data_inicio or data_fim or autor:
                print(f"\n[?] Procurando processo com:")
                if data_inicio and data_fim:
                    print(f"   [DATE] Data de Autuação: {data_inicio} até {data_fim}")
                elif data_inicio:
                    print(f"   [DATE] Data de Autuação: a partir de {data_inicio}")
                elif data_fim:
                    print(f"   [DATE] Data de Autuação: até {data_fim}")
                if autor:
                    print(f"   [USER] Autor: {autor}")
                
                processo_encontrado = filtrar_e_clicar_processo(page, context, data_inicio, data_fim, autor, max_processos)
                
                if processo_encontrado:
                    print("\n[OK] Processo encontrado e selecionado!")
                else:
                    print("\n[!] Nenhum processo encontrado com os critérios especificados")
            else:
                print("\n[!] Nenhum filtro de Data/Autor especificado")
            
            print("\n[OK] Consulta realizada!")
            print("[...] Navegador permanecerá aberto (Ctrl+C para sair)")
            
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\n[STOP] Fechando navegador...")
            
            print("🔒 Fechando navegador...")
            try:
                context.close()
                browser.close()
                print("[v] Navegador fechado")
            except:
                pass
                
    except Exception as e:
        print(f"\n[X] Erro durante execução: {e}")
        import traceback
        traceback.print_exc()
        raise

def abrir_eproc_com_perfil_chrome_e_consultar(
    url_consulta: str,
    numero_oab: str = "",
    classe_processual: str = "",
    user_data_dir: str = None
):
    """
    [OK] MÉTODO RECOMENDADO: Abre o eproc usando o perfil REAL do Chrome
    e preenche automaticamente o formulário de consulta.
    
    Isso contorna totalmente o 2FA porque:
    - Cookies já existem
    - Fingerprint já foi validado
    - Sessão já está confiável
    
    Args:
        url_consulta: URL da página de consulta
        numero_oab: Número da OAB (informado pelo chamador / formulário)
        classe_processual: Classe processual (deixe vazio se não quiser preencher)
        user_data_dir: Caminho do perfil do Chrome (None = usa padrão)
    """
    # Caminho padrão do Chrome no Windows
    if user_data_dir is None:
        user_data_dir = (
            Path.home()
            / "AppData"
            / "Local"
            / "Google"
            / "Chrome"
            / "User Data"
        )

    if not Path(user_data_dir).exists():
        raise FileNotFoundError(
            f"[X] Perfil do Chrome não encontrado: {user_data_dir}\n"
            "[i] Execute encontrar_perfil_chrome.py para localizar o perfil"
        )

    print(f"📌 Usando perfil do Chrome em: {user_data_dir}")
    print("[!] CERTIFIQUE-SE de que o Chrome esteja FECHADO!")

    print("[?] Verificando se o Chrome está fechado...")
    try:
        import psutil
        chrome_processes = [p for p in psutil.process_iter(['name']) if 'chrome' in p.info['name'].lower()]
        if chrome_processes:
            print(f"[!] ATENÇÃO: Encontrados {len(chrome_processes)} processos do Chrome ainda rodando!")
            print("[i] Tentando continuar mesmo assim...")
        else:
            print("[v] Nenhum processo do Chrome encontrado")
    except ImportError:
        print("[!] psutil não instalado, pulando verificação de processos")
    except Exception as e:
        print(f"[!] Erro ao verificar processos: {e}")

    try:
        print("[>] Iniciando Playwright...")
        with sync_playwright() as p:
            print("[v] Playwright iniciado")
            print("[>] Iniciando navegador com perfil persistente...")
            print("[...] Isso pode levar alguns segundos...")
            
            try:
                print("   Configurando opções do navegador...")
                print(f"   User Data Dir: {user_data_dir}")
                print("   Channel: chrome")
                print("   Headless: False")
                
                # Força flush do output para ver os logs em tempo real
                import sys
                sys.stdout.flush()
                
                # MÉTODO ALTERNATIVO: Usa launch normal com user-data-dir
                # Isso é mais estável que launch_persistent_context
                print("   [...] Iniciando navegador (método alternativo mais estável)...")
                sys.stdout.flush()
                
                browser = p.chromium.launch(
                    channel="chrome",  # Chrome REAL (não Chromium)
                    headless=True,
                    args=[
                        f"--user-data-dir={user_data_dir}",
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                        "--disable-setuid-sandbox",
                    ],
                    timeout=60000,  # 1 minuto de timeout
                )
                
                print("[v] Navegador iniciado!")
                sys.stdout.flush()
                
                # Cria um contexto e página
                context = browser.new_context(
                    viewport={"width": 1920, "height": 1080},
                )
                page = context.new_page()
                print("[v] Página criada")
                sys.stdout.flush()
                
            except Exception as e:
                print(f"\n[X] Erro ao iniciar navegador: {e}")
                print(f"   Tipo do erro: {type(e).__name__}")
                import traceback
                print("\n   Stack trace completo:")
                traceback.print_exc()
                print("\n[i] Tentando método de fallback (sem perfil)...")
                
                # Fallback: tenta sem perfil e carrega cookies depois
                try:
                    print("   Iniciando navegador sem perfil...")
                    browser = p.chromium.launch(
                        channel="chrome",
                        headless=True,
                        args=[
                            "--disable-blink-features=AutomationControlled",
                        ],
                    )
                    context = browser.new_context(
                        viewport={"width": 1920, "height": 1080},
                    )
                    page = context.new_page()
                    print("[v] Navegador iniciado (sem perfil - você precisará fazer login)")
                    print("[!] ATENÇÃO: Você precisará fazer login manualmente!")
                except Exception as e2:
                    print(f"[X] Erro no método de fallback também: {e2}")
                    print("\n[i] Possíveis soluções:")
                    print("   1. Feche TODOS os processos do Chrome:")
                    print("      - Abra Gerenciador de Tarefas (Ctrl+Shift+Esc)")
                    print("      - Finalize todos os processos 'chrome.exe'")
                    print("   2. Reinicie o computador")
                    print("   3. Verifique se o perfil do Chrome não está corrompido")
                    print("   4. Tente usar o método com cookies:")
                    print("      Edite eproc_browser.py e use: abrir_eproc_com_cookies(...)")
                    raise

            print(f"[NET] Navegando para página de consulta...")
            print(f"   URL: {url_consulta}")
            try:
                page.goto(url_consulta, wait_until="networkidle", timeout=60000)
                print("[v] Página carregada")
                time.sleep(2)  # Aguarda renderização completa
            except Exception as e:
                print(f"[!] Erro ao navegar: {e}")
                print("[i] Continuando mesmo assim...")

            # Preenche o formulário
            print("[FORM] Iniciando preenchimento do formulário...")
            preencher_formulario_consulta(page, numero_oab, classe_processual)

            print("\n[OK] Consulta realizada com sucesso!")
            print("[...] Navegador permanecerá aberto (Ctrl+C para sair)")

            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                print("\n[STOP] Fechando navegador...")

            print("🔒 Fechando navegador...")
            try:
                context.close()
                browser.close()
                print("[v] Navegador fechado")
            except:
                pass
            
    except Exception as e:
        print(f"\n[X] Erro durante execução: {e}")
        import traceback
        traceback.print_exc()
        print("\n[i] Dicas:")
        print("   - Certifique-se de que o Chrome está completamente fechado")
        print("   - Verifique se o perfil do Chrome está correto")
        print("   - Tente executar como administrador")
        raise

def preencher_formulario_consulta(page, numero_oab: str = "", classe_processual: str = ""):
    """
    Preenche o formulário de consulta de processos por OAB
    
    Args:
        page: Objeto page do Playwright
        numero_oab: Número da OAB (informado pelo chamador / formulário)
        classe_processual: Classe processual (variável, deixe vazio se não quiser preencher)
    """
    try:
        print("\n📋 Preenchendo formulário de consulta...")
        
        # Aguarda a página carregar completamente
        print("  -> Aguardando página carregar...")
        page.wait_for_load_state("networkidle", timeout=60000)
        time.sleep(3)  # Aguarda renderização
        
        # Verifica se há um formulário na página
        form_count = page.locator("form").count()
        print(f"  -> Formulários encontrados na página: {form_count}")
        
        if form_count == 0:
            print("  [!] Nenhum formulário encontrado na página!")
            print(f"  -> URL atual: {page.url}")
            print("  -> Título da página: " + page.title())
            raise Exception("Formulário não encontrado na página")

        # 1. Seleciona a opção "OAB" no select
        print("  -> Procurando select para selecionar opção 'OAB'...")
        select_element = None
        
        # Estratégia 1: XPath original
        try:
            select_xpath = "/html/body/div[1]/div[3]/div[2]/div/div[1]/form/div[4]/fieldset/div[1]/dl/dd/select"
            select_element = page.locator(f"xpath={select_xpath}")
            select_element.wait_for(state="visible", timeout=10000)
            print("  [v] Select encontrado (XPath original)")
        except:
            # Estratégia 2: Procura qualquer select no formulário
            try:
                print("  -> Tentando método alternativo (procurando qualquer select no form)...")
                selects = page.locator("form select")
                select_count = selects.count()
                print(f"  -> Selects encontrados: {select_count}")
                
                if select_count > 0:
                    # Pega o primeiro select visível
                    for i in range(select_count):
                        try:
                            sel = selects.nth(i)
                            if sel.is_visible():
                                select_element = sel
                                print(f"  [v] Select encontrado (índice {i})")
                                break
                        except:
                            continue
            except Exception as e:
                print(f"  [!] Erro ao procurar select: {e}")
        
        if select_element is None or select_element.count() == 0:
            raise Exception("Não foi possível encontrar o select no formulário")
        
        print("  -> Selecionando opção 'OAB'...")
        
        # Seleciona a opção OAB
        opcao_selecionada = False
        try:
            # Tenta primeiro pelo índice (option[4] = índice 3 em 0-based)
            select_element.select_option(index=3)
            print("  [v] Opção 'OAB' selecionada (por índice)")
            opcao_selecionada = True
        except Exception as e:
            print(f"  [!] Erro ao selecionar por índice: {e}")
            # Tenta por valor
            try:
                select_element.select_option(value="OAB")
                print("  [v] Opção 'OAB' selecionada (por valor)")
                opcao_selecionada = True
            except:
                # Tenta por label/texto
                try:
                    select_element.select_option(label="OAB")
                    print("  [v] Opção 'OAB' selecionada (por label)")
                    opcao_selecionada = True
                except:
                    # Tenta encontrar a opção pelo texto
                    try:
                        options = select_element.locator("option")
                        option_count = options.count()
                        for i in range(option_count):
                            opt = options.nth(i)
                            texto = opt.inner_text().upper()
                            if "OAB" in texto:
                                select_element.select_option(index=i)
                                print(f"  [v] Opção 'OAB' selecionada (encontrada no índice {i})")
                                opcao_selecionada = True
                                break
                    except:
                        pass
        
        if not opcao_selecionada:
            print("  [!] Não foi possível selecionar 'OAB' automaticamente")
            print("  [i] Você pode selecionar manualmente no navegador")
        
        time.sleep(1)

        # 2. Preenche o campo "Número OAB"
        print(f"  -> Preenchendo campo 'Número OAB' com: {numero_oab}")
        
        numero_oab_input = None
        
        # Método principal: Procura por atributos name/id/placeholder contendo "oab"
        try:
            numero_oab_input = page.locator(
                "input[name*='oab' i], input[id*='oab' i], input[placeholder*='OAB' i]"
            ).first
            numero_oab_input.wait_for(state="visible", timeout=5000)
            print("  [v] Campo encontrado (por atributo)")
        except:
            try:
                # Fallback 1: Procura input de texto no mesmo fieldset após o select
                numero_oab_input = page.locator(
                    "xpath=/html/body/div[1]/div[3]/div[2]/div/div[1]/form/div[4]/fieldset//input[@type='text']"
                ).first
                numero_oab_input.wait_for(state="visible", timeout=5000)
                print("  [v] Campo encontrado (por XPath)")
            except:
                try:
                    # Fallback 2: Procura qualquer input no fieldset
                    numero_oab_input = page.locator(
                        "xpath=/html/body/div[1]/div[3]/div[2]/div/div[1]/form/div[4]/fieldset//input"
                    ).first
                    numero_oab_input.wait_for(state="visible", timeout=5000)
                    print("  [v] Campo encontrado (por fieldset)")
                except:
                    # Fallback 3: Procura pelo label "Número OAB" e depois o input
                    try:
                        label = page.locator("text=Número OAB, text=Número, text=OAB").first
                        if label.count() > 0:
                            numero_oab_input = label.locator("..").locator("input").first
                            numero_oab_input.wait_for(state="visible", timeout=5000)
                            print("  [v] Campo encontrado (por label)")
                    except:
                        pass

        if numero_oab_input is None:
            # Última tentativa: procura qualquer input de texto no formulário
            print("  [!] Tentando última estratégia (qualquer input de texto no form)...")
            try:
                inputs = page.locator("form input[type='text']")
                input_count = inputs.count()
                print(f"  -> Inputs de texto encontrados: {input_count}")
                
                if input_count > 0:
                    # Pega o primeiro input visível após o select
                    numero_oab_input = inputs.first
                    if numero_oab_input.is_visible():
                        print("  [v] Campo encontrado (última estratégia)")
                    else:
                        numero_oab_input = None
            except:
                pass
        
        if numero_oab_input is None:
            print("  [X] Não foi possível encontrar o campo 'Número OAB'")
            print(f"  -> URL atual: {page.url}")
            print("  [i] Você pode preencher manualmente no navegador")
            raise Exception("Campo 'Número OAB' não encontrado")
        
        try:
            if not numero_oab_input.is_visible():
                print("  [X] Campo encontrado mas não está visível")
                raise Exception("Campo 'Número OAB' não está visível")
        except:
            # Se count() não funcionar, tenta is_visible diretamente
            try:
                numero_oab_input.wait_for(state="visible", timeout=5000)
            except:
                print("  [X] Campo encontrado mas não está visível")
                raise Exception("Campo 'Número OAB' não está visível")

        # Limpa e preenche o campo
        numero_oab_input.click()
        time.sleep(0.5)
        numero_oab_input.fill("")  # Limpa
        time.sleep(0.5)
        numero_oab_input.fill(numero_oab)
        print(f"  [v] Campo 'Número OAB' preenchido: {numero_oab}")
        time.sleep(1)

        # 3. Preenche o campo "Classe processual" (se fornecido)
        if classe_processual:
            print(f"  -> Preenchendo campo 'Classe processual' com: {classe_processual}")
            try:
                # PASSO 1: Clica no botão para abrir o dropdown
                print("     -> Clicando no botão para abrir dropdown de classe processual...")
                botao_dropdown = None
                
                try:
                    # Procura o botão com classe "ms-choice"
                    botao_dropdown = page.locator("button.ms-choice")
                    botao_dropdown.wait_for(state="visible", timeout=10000)
                    print("     [v] Botão encontrado")
                except:
                    # Tenta encontrar qualquer botão próximo a "classe"
                    try:
                        # Procura por contexto relacionado a classe
                        botao_dropdown = page.locator("button[class*='ms-choice'], button[class*='choice']")
                        if botao_dropdown.count() > 0:
                            botao_dropdown = botao_dropdown.first
                            botao_dropdown.wait_for(state="visible", timeout=10000)
                            print("     [v] Botão encontrado (método alternativo)")
                        else:
                            raise Exception("Botão não encontrado")
                    except:
                        raise Exception("Não foi possível encontrar o botão do dropdown")
                
                # Clica no botão para abrir o dropdown
                botao_dropdown.click()
                print("     [v] Botão clicado, dropdown aberto")
                time.sleep(1)  # Aguarda o dropdown abrir
                
                # PASSO 2: Preenche o campo de pesquisa
                print(f"     -> Digitando '{classe_processual}' no campo de pesquisa...")
                campo_pesquisa = None
                
                try:
                    # Procura o input de pesquisa com os atributos específicos
                    campo_pesquisa = page.locator(
                        "input[type='text'][autocomplete='off'][aria-description*='Pesquisar']"
                    )
                    campo_pesquisa.wait_for(state="visible", timeout=10000)
                    print("     [v] Campo de pesquisa encontrado")
                except:
                    # Método alternativo: procura qualquer input de texto visível após abrir o dropdown
                    try:
                        inputs = page.locator("input[type='text']")
                        input_count = inputs.count()
                        for i in range(input_count):
                            inp = inputs.nth(i)
                            if inp.is_visible():
                                # Verifica se tem os atributos corretos
                                autocomplete = inp.get_attribute("autocomplete")
                                if autocomplete == "off":
                                    campo_pesquisa = inp
                                    print(f"     [v] Campo de pesquisa encontrado (método alternativo, índice {i})")
                                    break
                    except:
                        pass
                
                if campo_pesquisa is None:
                    raise Exception("Campo de pesquisa não encontrado")
                
                # Limpa e preenche o campo
                campo_pesquisa.click()
                time.sleep(0.3)
                campo_pesquisa.fill("")  # Limpa
                time.sleep(0.3)
                campo_pesquisa.fill(classe_processual)
                print(f"     [v] Texto digitado: {classe_processual}")
                time.sleep(1)  # Aguarda os resultados aparecerem
                
                # PASSO 3: Seleciona o checkbox
                print("     -> Procurando checkbox para selecionar...")
                checkbox_classe = None
                
                try:
                    # Procura o checkbox com name="selectItemselIdClasse" e value="0000000007"
                    checkbox_classe = page.locator(
                        "input[type='checkbox'][name='selectItemselIdClasse'][value='0000000007']"
                    )
                    checkbox_classe.wait_for(state="visible", timeout=10000)
                    print("     [v] Checkbox encontrado")
                except:
                    # Método alternativo: procura qualquer checkbox com name="selectItemselIdClasse"
                    try:
                        checkbox_classe = page.locator("input[type='checkbox'][name='selectItemselIdClasse']")
                        if checkbox_classe.count() > 0:
                            # Se houver múltiplos, tenta encontrar o que corresponde ao texto pesquisado
                            # Ou simplesmente seleciona o primeiro
                            checkbox_classe = checkbox_classe.first
                            checkbox_classe.wait_for(state="visible", timeout=10000)
                            print("     [v] Checkbox encontrado (método alternativo)")
                        else:
                            raise Exception("Checkbox não encontrado")
                    except:
                        pass
                
                if checkbox_classe is None:
                    raise Exception("Checkbox não encontrado")
                
                # Verifica se já está marcado, se não, marca
                if not checkbox_classe.is_checked():
                    checkbox_classe.check()
                    print("     [v] Checkbox marcado")
                else:
                    print("     [v] Checkbox já estava marcado")
                
                time.sleep(1)
                print(f"  [v] Campo 'Classe processual' preenchido com sucesso!")
                
            except Exception as e:
                print(f"  [!] Erro ao preencher 'Classe processual': {e}")
                import traceback
                traceback.print_exc()
                print("  [i] Você pode preencher manualmente no navegador")

        # 5. Clica no botão "Consultar"
        print("  -> Clicando no botão 'Consultar'...")
        consultar_button_xpath = "/html/body/div[1]/div[3]/div[2]/div/div[1]/form/div[5]/button[1]"
        consultar_button = page.locator(f"xpath={consultar_button_xpath}")
        consultar_button.wait_for(state="visible", timeout=15000)
        consultar_button.click()
        print("  [v] Botão 'Consultar' clicado")

        # Aguarda o resultado da consulta
        print("  -> Aguardando resultado da consulta...")
        page.wait_for_load_state("networkidle", timeout=60000)
        time.sleep(3)
        print("  [v] Consulta realizada com sucesso!")

    except Exception as e:
        print(f"\n[X] Erro ao preencher formulário: {e}")
        import traceback
        traceback.print_exc()
        print("\n[i] Dica: Verifique se a página carregou corretamente")
        print("[i] Você pode preencher manualmente e continuar usando o navegador")

def baixar_e_transcrever_pdfs_evento1(page, numero_processo: str):
    """
    Procura o evento número 1 na tabela tblEventos e baixa todos os PDFs,
    depois transcreve para texto e salva em arquivos .txt
    """
    print("\n [>] Processando tabela de eventos...")
    
    try:
        # Aguarda a tabela aparecer
        page.wait_for_selector("#tblEventos", timeout=10000)
        print("  [v] Tabela de eventos encontrada")
        
        # Procura a linha do evento 1
        linhas = page.locator("#tblEventos tbody tr")
        total_linhas = linhas.count()
        print(f"  [i] Total de eventos encontrados: {total_linhas}")
        
        evento1_encontrado = False
        documentos_pdfs = []
        
        for i in range(total_linhas):
            linha = linhas.nth(i)
            colunas = linha.locator("td")
            
            # Primeira coluna contém o número do evento
            try:
                evento_num = colunas.nth(0).inner_text().strip()
                # Remove espaços e caracteres não numéricos do início
                evento_num = evento_num.split()[0] if evento_num.split() else ""
                
                if evento_num == "1":
                    print(f"  [OK] Evento 1 encontrado!")
                    evento1_encontrado = True
                    
                    # Última coluna contém os documentos
                    coluna_docs = colunas.nth(4)  # 5ª coluna (índice 4)
                    
                    # Procura todos os links de documentos PDF
                    links_pdf = coluna_docs.locator("a.infraLinkDocumento[data-mimetype='pdf']")
                    total_pdfs = links_pdf.count()
                    
                    print(f"  [i] Total de PDFs encontrados: {total_pdfs}")
                    
                    for j in range(total_pdfs):
                        link = links_pdf.nth(j)
                        href = link.get_attribute("href")
                        nome_doc = link.get_attribute("data-nome") or f"documento_{j+1}"
                        doc_id = link.get_attribute("data-doc") or ""
                        
                        if href:
                            # Converte URL relativa para absoluta
                            if href.startswith("controlador.php"):
                                base_url = page.url.split("/eproc/")[0] + "/eproc/"
                                href = urljoin(base_url, href)
                            
                            documentos_pdfs.append({
                                "url": href,
                                "nome": nome_doc,
                                "doc_id": doc_id
                            })
                            print(f"     -> PDF {j+1}: {nome_doc}")
                    
                    break
            except Exception as e:
                continue
        
        if not evento1_encontrado:
            print("  [!] Evento 1 não encontrado na tabela")
            return False
        
        if not documentos_pdfs:
            print("  [!] Nenhum PDF encontrado no evento 1")
            return False
        
        # Cria diretório para salvar os arquivos
        dir_downloads = Path("downloads") / numero_processo.replace("/", "_")
        dir_downloads.mkdir(parents=True, exist_ok=True)
        print(f"  [i] Diretório de downloads: {dir_downloads}")
        
        # Baixa cada PDF e extrai o texto usando PyMuPDF
        for idx, doc in enumerate(documentos_pdfs, 1):
            try:
                print(f"\n  [>] Processando PDF {idx}/{len(documentos_pdfs)}: {doc['nome']}")
                
                pdf_path = dir_downloads / f"{doc['nome']}_{doc['doc_id']}.pdf"
                txt_path = dir_downloads / f"{doc['nome']}_{doc['doc_id']}.txt"
                
                if not HAS_PYMUPDF:
                    print(f"     [!] PyMuPDF não disponível. Instale com: pip install pymupdf")
                    continue
                
                # Procura o link na página atual
                link_element = page.locator(f"a.infraLinkDocumento[data-doc='{doc['doc_id']}']")
                
                if link_element.count() == 0:
                    # Tenta encontrar pelo nome do documento
                    link_element = page.locator(f"a.infraLinkDocumento[data-nome='{doc['nome']}']")
                
                if link_element.count() > 0:
                    print(f"     [i] Link encontrado, abrindo PDF...")
                    
                    # Abre o link em nova aba (isso garante que a sessão seja mantida)
                    context = page.context
                    pdf_page = None
                    pdf_data = None
                    texto_extraido = False
                    
                    try:
                        # Variável para capturar o PDF via interceptação de rede
                        captured_pdf_data = None
                        
                        def capture_response(response):
                            nonlocal captured_pdf_data
                            try:
                                content_type = response.headers.get('content-type', '').lower()
                                url = response.url.lower()
                                
                                # Captura se for PDF
                                if 'application/pdf' in content_type or url.endswith('.pdf') or 'pdf' in url:
                                    body = response.body()
                                    if body and (body.startswith(b'%PDF') or body.startswith(b'PK')):
                                        captured_pdf_data = body
                                        print(f"     [v] PDF capturado via interceptacao de rede ({len(body)} bytes)")
                            except:
                                pass
                        
                        # Abre em nova aba com interceptação de rede ativa
                        print(f"     [i] Abrindo PDF em nova aba com interceptacao de rede...")
                        
                        with context.expect_page(timeout=30000) as new_page_info:
                            link_element.click()
                        
                        pdf_page = new_page_info.value
                        
                        # Registra o handler de interceptação
                        pdf_page.on("response", capture_response)
                        
                        # Aguarda a página carregar completamente
                        pdf_page.wait_for_load_state("networkidle", timeout=60000)
                        time.sleep(3)  # Aguarda PDF renderizar
                        
                        pdf_url = pdf_page.url
                        print(f"     [i] URL do PDF: {pdf_url[:100]}...")
                        
                        # Se capturou o PDF via rede, usa ele
                        if captured_pdf_data:
                            pdf_data = captured_pdf_data
                            print(f"     [v] Usando PDF capturado via rede")
                        else:
                            # Método 2: PyAutoGUI só com EPROC_PDF_PYAUTOGUI=1 (senão rouba foco/teclado do Windows)
                            pdf_data = None
                            if _usar_pyautogui_pdf_save():
                                print("     [i] EPROC_PDF_PYAUTOGUI=1: salvando PDF via diálogo do Windows (evite mexer no teclado)...")
                                windows_downloads = Path(os.path.expanduser("~")) / "Downloads"
                                arquivos_antes = set(windows_downloads.glob("*.pdf"))
                                arquivos_antes.update(windows_downloads.glob("*.crdownload"))
                                try:
                                    pyautogui.FAILSAFE = False
                                except Exception:
                                    pass
                                pdf_page.bring_to_front()
                                time.sleep(1)
                                pyautogui.hotkey("ctrl", "s")
                                time.sleep(2)
                                nome_arquivo = pdf_path.stem
                                pyautogui.typewrite(nome_arquivo, interval=0.05)
                                time.sleep(0.5)
                                pyautogui.press("enter")
                                print("     [i] Aguardando download completar...")
                                tempo_inicio = time.time()
                                arquivo_baixado = None
                                while time.time() - tempo_inicio < 30:
                                    time.sleep(1)
                                    arquivos_atuais = set(windows_downloads.glob("*.pdf"))
                                    novos_arquivos = arquivos_atuais - arquivos_antes
                                    if novos_arquivos:
                                        for arq in novos_arquivos:
                                            if arq.stat().st_size > 0:
                                                arquivo_baixado = arq
                                                break
                                    if arquivo_baixado:
                                        break
                                if arquivo_baixado and arquivo_baixado.exists():
                                    print(f"     [v] Arquivo baixado: {arquivo_baixado}")
                                    if arquivo_baixado != pdf_path:
                                        shutil.move(str(arquivo_baixado), str(pdf_path))
                                        print(f"     [v] Arquivo movido para: {pdf_path}")
                                    pdf_data = pdf_path.read_bytes()
                            else:
                                print("     [i] Salvamento com PyAutoGUI desligado (não interfere no seu teclado/mouse).")
                                print("         Defina EPROC_PDF_PYAUTOGUI=1 se precisar do fluxo antigo com 'Salvar como'.")
                                try:
                                    pdf_page.keyboard.press("Control+S")
                                    time.sleep(1)
                                except Exception:
                                    pass

                            if pdf_data is None:
                                # Método 3: extrair texto do visualizador
                                print("     [i] Tentando extrair texto do visualizador do PDF...")
                                
                                try:
                                    # Tenta usar PDF.js ou selecionar texto
                                    texto_completo = pdf_page.evaluate("""
                                        async () => {
                                            try {
                                                // Método 1: PDF.js
                                                if (window.PDFViewerApplication && window.PDFViewerApplication.pdfDocument) {
                                                    const pdf = window.PDFViewerApplication.pdfDocument;
                                                    let texto = '';
                                                    for (let i = 1; i <= pdf.numPages; i++) {
                                                        const page = await pdf.getPage(i);
                                                        const textContent = await page.getTextContent();
                                                        texto += textContent.items.map(item => item.str).join(' ') + '\\n';
                                                    }
                                                    return texto;
                                                }
                                                
                                                // Método 2: Ctrl+A e copiar
                                                document.body.focus();
                                                document.execCommand('selectAll');
                                                const selection = window.getSelection();
                                                if (selection && selection.toString().length > 50) {
                                                    return selection.toString();
                                                }
                                                
                                                // Método 3: Procura por elementos de texto
                                                const textLayers = document.querySelectorAll('.textLayer span, .text-layer span, [data-text]');
                                                if (textLayers.length > 0) {
                                                    return Array.from(textLayers).map(el => el.textContent).join(' ');
                                                }
                                                
                                                return '';
                                            } catch (e) {
                                                return '';
                                            }
                                        }
                                    """)
                                    
                                    if texto_completo and len(texto_completo.strip()) > 50:
                                        print(f"     [v] Texto extraído do visualizador ({len(texto_completo)} chars)")
                                        with open(txt_path, 'w', encoding='utf-8') as f:
                                            f.write(texto_completo)
                                        texto_extraido = True
                                        print(f"     [v] Texto salvo: {txt_path}")
                                    else:
                                        print(f"     [!] Extração do visualizador falhou")
                                except Exception as e:
                                    print(f"     [!] Erro na extração do visualizador: {e}")
                        
                        # Se tem pdf_data, extrai texto com PyMuPDF
                        if pdf_data and not texto_extraido:
                            # Verifica se é ZIP
                            if pdf_data.startswith(b'PK'):
                                print(f"     [i] Arquivo é ZIP, extraindo PDF...")
                                with zipfile.ZipFile(io.BytesIO(pdf_data), 'r') as zip_ref:
                                    for file_name in zip_ref.namelist():
                                        if file_name.lower().endswith('.pdf'):
                                            pdf_data = zip_ref.read(file_name)
                                            print(f"     [v] PDF extraído do ZIP")
                                            break
                            
                            # Salva o PDF
                            with open(pdf_path, 'wb') as f:
                                f.write(pdf_data)
                            print(f"     [v] PDF salvo: {pdf_path} ({len(pdf_data) / 1024:.2f} KB)")
                            
                            # Extrai texto com PyMuPDF
                            print(f"     [i] Extraindo texto com PyMuPDF...")
                            doc_pdf = fitz.open(stream=pdf_data, filetype="pdf")
                            texto_completo = ""
                            
                            for page_num in range(len(doc_pdf)):
                                page_pdf = doc_pdf[page_num]
                                texto_pagina = page_pdf.get_text()
                                texto_completo += texto_pagina + "\n"
                            
                            doc_pdf.close()
                            texto_completo = texto_completo.strip()
                            
                            if len(texto_completo) > 10:
                                with open(txt_path, 'w', encoding='utf-8') as f:
                                    f.write(texto_completo)
                                texto_extraido = True
                                print(f"     [v] Texto extraído ({len(texto_completo)} chars): {txt_path}")
                            else:
                                print(f"     [!] PDF não contém texto extraível")
                        
                        # Se nenhum método funcionou
                        if not texto_extraido and not pdf_data:
                            print(f"     [!] Nenhum método de download/extração funcionou")
                            with open(txt_path, 'w', encoding='utf-8') as f:
                                f.write(f"[ERRO] Não foi possível baixar/extrair o documento.\nURL: {pdf_url}")
                    
                    except Exception as e:
                        print(f"     [!] Erro ao processar documento: {e}")
                        import traceback
                        traceback.print_exc()
                        with open(txt_path, 'w', encoding='utf-8') as f:
                            f.write(f"[ERRO] {str(e)}")
                    
                    finally:
                        # Fecha a aba do PDF se foi aberta
                        if pdf_page:
                            try:
                                pdf_page.close()
                            except:
                                pass
                else:
                    print(f"     [!] Link não encontrado na página")
                    with open(txt_path, 'w', encoding='utf-8') as f:
                        f.write("[ERRO] Link do documento não encontrado na página.")
                        
            except Exception as e:
                print(f"     [!] Erro ao processar {doc['nome']}: {e}")
                import traceback
                traceback.print_exc()
                txt_path = dir_downloads / f"{doc['nome']}_{doc['doc_id']}.txt"
                with open(txt_path, 'w', encoding='utf-8') as f:
                    f.write(f"[ERRO] Erro ao processar documento.\nErro: {str(e)}")
                continue
        
        print(f"\n  [OK] Processamento concluído! Arquivos em: {dir_downloads}")
        return True
        
    except Exception as e:
        print(f"  [!] Erro ao processar tabela de eventos: {e}")
        import traceback
        traceback.print_exc()
        return False


def _datatable_ir_para_primeira_pagina(page) -> None:
    """
    Cada execução deve começar na página 1. Sem isso, DataTables (stateSave) ou a aba
    ainda na última página da rodada anterior faz parecer que 'só avança 1 página por run'.
    """
    try:
        ok = page.evaluate(
            """() => {
                try {
                    Object.keys(localStorage).forEach(function (k) {
                        if (k.indexOf('DataTables') !== -1 && k.indexOf('divInfraAreaTabela') !== -1)
                            localStorage.removeItem(k);
                    });
                } catch (e) {}
                const $ = window.jQuery || window.$;
                if (!$ || !$.fn || !$.fn.DataTable) return false;
                const el = document.querySelector('#divInfraAreaTabela');
                if (!el || !$.fn.DataTable.isDataTable(el)) return false;
                const api = $(el).DataTable();
                try {
                    if (api.state && typeof api.state.clear === 'function')
                        api.state.clear();
                } catch (e) {}
                api.page(0).draw(false);
                return true;
            }"""
        )
        if ok:
            time.sleep(0.5)
            for _ in range(40):
                time.sleep(0.1)
                try:
                    at0 = page.evaluate(
                        """() => {
                            try {
                                const $ = window.jQuery || window.$;
                                const el = document.querySelector('#divInfraAreaTabela');
                                if (!el || !$ || !$.fn.DataTable.isDataTable(el)) return true;
                                return $(el).DataTable().page.info().page === 0;
                            } catch (e) { return true; }
                        }"""
                    )
                    if at0:
                        break
                except Exception:
                    break
            print("  [v] Tabela na página 1 (reset de sessão DataTables / localStorage)")
            return
    except Exception:
        pass
    try:
        pl = page.locator("#divInfraAreaTabela_first:not(.disabled) a")
        if pl.count() > 0:
            pl.first.click(timeout=10000)
            time.sleep(0.8)
            print("  [v] Clique em 'Primeira' — página 1")
            return
    except Exception:
        pass
    try:
        pl = page.locator("li.paginate_button.first:not(.disabled) a")
        if pl.count() > 0:
            pl.first.click(timeout=10000)
            time.sleep(0.8)
            print("  [v] Clique em 'Primeira' (fallback) — página 1")
    except Exception:
        print("  [i] Não foi possível forçar página 1; a lista pode continuar da página em que estava.")


def _assinatura_linha_tabela_processos(page) -> str:
    """Texto da 1ª linha inteira (menos colisão que só a 1ª célula em páginas distintas)."""
    try:
        rows = page.locator("#divInfraAreaTabela tbody tr")
        if rows.count() == 0:
            rows = page.locator("table tbody tr")
        if rows.count() == 0:
            return ""
        return rows.nth(0).inner_text(timeout=5000).strip()[:800]
    except Exception:
        return ""


def _pausa_com_keepalive(page, segundos: int) -> None:
    """
    Espera `segundos` sem deixar a sessão esfriar: a cada 10s faz um scroll
    suave e lê o título da página para manter o CDP/Chrome ativo.
    """
    fim = time.monotonic() + segundos
    tick = 0
    while time.monotonic() < fim:
        restante = int(fim - time.monotonic())
        if tick > 0 and tick % 10 == 0:
            try:
                page.evaluate("window.scrollBy(0, 1); window.scrollBy(0, -1);")
                page.title()
            except Exception:
                pass
            if restante > 5:
                print(f"       ... {restante}s restantes")
        time.sleep(1)
        tick += 1


def _pagina_ativa_numero(page) -> str:
    """Texto do link com aria-current='page' no paginador (ex: '2', '3')."""
    try:
        return page.evaluate(
            """() => {
                const a = document.querySelector('#divInfraAreaTabela_paginate li.active a.page-link');
                return a ? a.textContent.trim() : '';
            }"""
        )
    except Exception:
        return ""


def _clicar_proximo_datatable_eproc(page) -> bool:
    """
    Clica em #divInfraAreaTabela_next > a[data-dt-idx=next].
    Detecta sucesso pela mudança do número da página ativa no paginador.
    Prints de debug para diagnosticar falhas.
    """
    antes = _pagina_ativa_numero(page)

    try:
        info = page.evaluate(
            """() => {
                const li = document.querySelector('#divInfraAreaTabela_next');
                if (!li) return { existe: false };
                return {
                    existe: true,
                    disabled: li.classList.contains('disabled'),
                    temLink: !!li.querySelector('a'),
                };
            }"""
        )
    except Exception:
        return False

    if not info or not info.get("existe") or info.get("disabled") or not info.get("temLink"):
        return False

    try:
        page.evaluate(
            """() => {
                const a = document.querySelector('#divInfraAreaTabela_next a');
                if (a) a.click();
            }"""
        )
    except Exception:
        return False

    for _ in range(150):
        time.sleep(0.1)
        depois = _pagina_ativa_numero(page)
        if depois and depois != antes:
            return True

    try:
        link = page.locator('#divInfraAreaTabela_next a[data-dt-idx="next"]')
        if link.count() > 0:
            link.first.click(timeout=10000, force=True)
            for _ in range(100):
                time.sleep(0.1)
                depois = _pagina_ativa_numero(page)
                if depois and depois != antes:
                    return True
    except Exception:
        pass

    return False


def filtrar_e_clicar_processo(
    page, context,
    data_inicio: str = "", data_fim: str = "", autor: str = "",
    max_processos: int = 5000,
    max_downloads: int = 5,
    delay_entre_processos: int = 15,
) -> bool:
    """
    Filtra a tabela de processos e clica nos que correspondem aos critérios.
    
    Args:
        page: Página do Playwright
        context: Contexto do navegador (para gerenciar abas)
        data_inicio: Data inicial do intervalo (ex: "01/01/2026")
        data_fim: Data final do intervalo (ex: "31/01/2026")
        autor: Nome do autor para filtrar (ex: "SANTANDER")
        max_processos: Linhas a examinar no total (páginas de 100); controla até onde vasculhar.
        max_downloads: Quantos processos baixar antes de parar (padrão 5).
        delay_entre_processos: Segundos de espera entre processos para evitar bloqueio (padrão 15).
    
    Returns:
        True se baixou pelo menos um processo, False caso contrário
    """
    
    def parse_data(data_str: str) -> datetime:
        """Converte string de data para datetime. Aceita formatos DD/MM/YYYY ou DD/MM/YYYY HH:MM:SS"""
        data_str = data_str.strip()
        # Tenta extrair apenas a parte da data (ignora hora se houver)
        partes = data_str.split(" ")
        data_parte = partes[0]  # Pega só a data (DD/MM/YYYY)
        
        try:
            return datetime.strptime(data_parte, "%d/%m/%Y")
        except ValueError:
            return None
    
    try:
        print("\n📋 Analisando tabela de processos...")
        print(f"  -> Limite de linhas a examinar: {max_processos} (100/pág = até {max_processos // 100} páginas)")
        print(f"  -> Limite de downloads: {max_downloads} processos")
        print(f"  -> Delay entre processos: {delay_entre_processos}s (evita bloqueio do eproc)")
        
        # Converte as datas de filtro para datetime
        dt_inicio = parse_data(data_inicio) if data_inicio else None
        dt_fim = parse_data(data_fim) if data_fim else None
        
        # Aguarda a tabela carregar
        try:
            page.wait_for_selector("table tbody tr", timeout=10000)
        except:
            print("  [!] Tabela não encontrada ou vazia")
            return False
        
        # Muda o select para 100 processos por página
        print("  -> Alterando para 100 processos por página...")
        try:
            select_length = page.locator("select[name='divInfraAreaTabela_length']")
            if select_length.count() > 0:
                select_length.select_option("100")
                time.sleep(2)  # Aguarda a tabela recarregar
                page.wait_for_load_state("networkidle", timeout=30000)
                print("  [v] Exibindo 100 processos por página")
            else:
                print("  [!] Select de quantidade não encontrado")
        except Exception as e:
            print(f"  [!] Erro ao mudar quantidade: {e}")
        
        print("  -> Voltando para a página 1 (evita continuar da rodada anterior no mesmo Chrome)...")
        _datatable_ir_para_primeira_pagina(page)
        
        processos_verificados = 0
        processos_sucesso = 0
        pagina_atual = 1
        max_paginas_seguranca = 2500  # evita loop infinito se paginação falhar silenciosamente
        
        while processos_verificados < max_processos and processos_sucesso < max_downloads:
            if pagina_atual > max_paginas_seguranca:
                print(f"\n  [!] Limite de páginas ({max_paginas_seguranca}) atingido — interrompendo varredura.")
                break
            print(f"\n  📄 Página {pagina_atual}:")
            
            # Encontra todas as linhas da tabela na página atual
            linhas = page.locator("table tbody tr")
            total_linhas = linhas.count()
            print(f"     -> Processos nesta página: {total_linhas}")
            
            if total_linhas == 0:
                print("  [!] Nenhum processo encontrado na tabela")
                return False
            
            # Todas as linhas desta página, até esgotar o orçamento global max_processos
            print(f"     -> Até {total_linhas} linhas nesta página (orçamento global: {max_processos - processos_verificados} restantes)...")
            
            for i in range(total_linhas):
                if processos_verificados >= max_processos:
                    break
                try:
                    linha = linhas.nth(i)
                    colunas = linha.locator("td")
                    
                    # Extrai os valores das colunas relevantes
                    col_data = colunas.nth(1)  # 2ª coluna - Data de Autuação
                    col_autor = colunas.nth(3)  # 4ª coluna - Autor
                    
                    data_processo_str = col_data.inner_text().strip() if col_data.count() > 0 else ""
                    autor_processo = col_autor.inner_text().strip() if col_autor.count() > 0 else ""
                    
                    processos_verificados += 1
                    
                    # Log de progresso a cada 10 processos
                    if processos_verificados % 10 == 0:
                        print(f"     ... verificados {processos_verificados}/{max_processos}")
                    
                    # Verifica se corresponde aos critérios
                    data_match = True
                    autor_match = True
                    
                    # Verifica intervalo de datas
                    if dt_inicio or dt_fim:
                        dt_processo = parse_data(data_processo_str)
                        if dt_processo:
                            if dt_inicio and dt_processo < dt_inicio:
                                data_match = False
                            if dt_fim and dt_processo > dt_fim:
                                data_match = False
                        else:
                            data_match = False
                    
                    if autor:
                        autor_match = autor.lower() in autor_processo.lower()
                    
                    if data_match and autor_match:
                        # Encontrou o processo!
                        numero_processo = colunas.nth(0).inner_text().strip()
                        print(f"\n  [OK] Processo {processos_sucesso + 1} encontrado (verificado {processos_verificados} de {max_processos}):")
                        print(f"     📄 Número: {numero_processo}")
                        print(f"     [DATE] Data: {data_processo_str}")
                        print(f"     [USER] Autor: {autor_processo}")
                        
                        # Clica no link do número do processo (abre em nova aba)
                        link_processo = colunas.nth(0).locator("a")
                        if link_processo.count() > 0:
                            print(f"\n  -> Clicando no processo {numero_processo}...")
                            
                            # Abre nova aba com o processo
                            nova_aba = None
                            try:
                                with context.expect_page(timeout=30000) as new_page_info:
                                    link_processo.click()
                                nova_aba = new_page_info.value
                                print("  [v] Nova aba aberta com o processo")
                                
                                # Configura handler para aceitar alerts automaticamente
                                def handle_dialog(dialog):
                                    print("  [v] Alert detectado, aceitando automaticamente...")
                                    dialog.accept()
                                
                                nova_aba.on("dialog", handle_dialog)
                                print("  [v] Handler de alert configurado")
                                
                            except Exception as e:
                                print(f"  [!] Erro ao abrir nova aba: {e}")
                                continue
                            
                            # Aguarda pagina carregar
                            try:
                                nova_aba.wait_for_load_state("domcontentloaded", timeout=30000)
                            except:
                                pass
                            time.sleep(3)
                            
                            # Procura e clica no botao "Acesso integra do processo"
                            print("  -> Procurando botao 'Acesso integra do processo'...")
                            btn_acesso = nova_aba.locator("a.infraButton:has-text('Acesso')")
                            
                            if btn_acesso.count() == 0:
                                btn_acesso = nova_aba.locator("a:has-text('Acesso íntegra')")
                            
                            if btn_acesso.count() > 0:
                                print("  [v] Botao encontrado, clicando...")
                                btn_acesso.first.click()
                                time.sleep(2)
                                
                                # ========================================
                                # AGUARDA CLOUDFLARE E CLICA NO BOTAO
                                # ========================================
                                print("  [...] AGUARDANDO CLOUDFLARE...")
                                print("     Aguardando iframe aparecer (max 90s)")
                                print("     Se nao clicar automaticamente, CLIQUE MANUALMENTE!")
                                
                                confirmado = False
                                max_espera = 90
                                tempo_limite_sucesso = 30  # Se passar 30s sem sucesso, usa método completo
                                captcha_sucesso = False
                                iframe_detectado = False
                                segundos_apos_iframe = 0
                                
                                for segundos in range(max_espera):
                                    time.sleep(1)
                                    
                                    if segundos > 0 and segundos % 15 == 0:
                                        print(f"     ... aguardando ({segundos}s)")
                                    
                                    # Verifica se o iframe apareceu
                                    iframe_visivel = False
                                    try:
                                        iframe_elem = nova_aba.locator("#ifrSubFrm")
                                        if iframe_elem.count() > 0 and iframe_elem.is_visible():
                                            iframe_visivel = True
                                            if not iframe_detectado:
                                                iframe_detectado = True
                                                print(f"  [v] Iframe detectado! ({segundos}s)")
                                                print("  [...] Aguardando captcha verificar...")
                                                time.sleep(5)  # Aguarda um pouco antes de começar a verificar
                                    except:
                                        pass
                                    
                                    if iframe_visivel and iframe_detectado:
                                        segundos_apos_iframe += 1
                                        
                                        # Verifica sucesso do captcha a cada 3 segundos (para não sobrecarregar)
                                        if segundos_apos_iframe % 3 == 0:
                                            try:
                                                iframe = nova_aba.frame_locator("#ifrSubFrm")
                                                
                                                # Verifica se há mensagens de verificação do Cloudflare
                                                verificando = iframe.locator("text=/verifying|checking|verificando|verificando seu navegador/i")
                                                tem_verificacao = verificando.count() > 0
                                                
                                                # Verifica se o botão está habilitado e visível
                                                btn = iframe.locator("button.btn-primary:has-text('Confirmar')")
                                                btn_ok = False
                                                if btn.count() > 0:
                                                    try:
                                                        btn_ok = btn.first.is_enabled() and btn.first.is_visible()
                                                    except:
                                                        pass
                                                
                                                # Se não tem verificação ativa E botão está OK, captcha passou!
                                                if not tem_verificacao and btn_ok:
                                                    captcha_sucesso = True
                                                    print(f"  [OK] Captcha passou com sucesso! ({segundos_apos_iframe}s após iframe)")
                                                    
                                            except Exception as e:
                                                pass  # Ignora erros de verificação
                                        
                                        # Se detectou sucesso rapidamente, apenas pressiona ENTER
                                        if captcha_sucesso and segundos_apos_iframe < tempo_limite_sucesso:
                                            print("  -> Confirmando com teclado no Chrome (CDP, sem roubar seu teclado)...")
                                            time.sleep(2)
                                            
                                            try:
                                                nova_aba.keyboard.press("Enter")
                                                print("  [v] Enter enviado para a aba do processo")
                                                
                                                # Aguarda um pouco para o alert aparecer
                                                time.sleep(1)
                                                
                                                # Tenta aceitar o alert se aparecer
                                                try:
                                                    nova_aba.wait_for_event("dialog", timeout=3000)
                                                except:
                                                    pass  # Se não aparecer em 3s, continua
                                                
                                                confirmado = True
                                                
                                            except Exception as e:
                                                print(f"     Erro ao pressionar ENTER: {e}")
                                            
                                            # Aguarda confirmacao
                                            print("  [...] Aguardando confirmacao (20s)...")
                                            time.sleep(20)
                                            
                                            # Processa a tabela de eventos e baixa PDFs do evento 1
                                            print("\n  [>] Processando tabela de eventos e baixando PDFs...")
                                            try:
                                                baixar_e_transcrever_pdfs_evento1(nova_aba, numero_processo)
                                            except Exception as e:
                                                print(f"  [!] Erro ao processar tabela: {e}")
                                            
                                            processos_sucesso += 1
                                            print(f"  [OK] Processo {processos_sucesso}/{max_downloads} processado!")
                                            if processos_sucesso >= max_downloads:
                                                print(f"\n  [LIMITE] {max_downloads} downloads atingido — encerrando.")
                                            break
                                        
                                        # Se demorou muito ou não detectou sucesso, usa método completo
                                        if segundos_apos_iframe >= tempo_limite_sucesso and not captcha_sucesso and not confirmado:
                                            print(f"  [!] Tempo limite atingido ({tempo_limite_sucesso}s) - Usando método completo")
                                            print("  [...] Aguardando botao carregar (5s)...")
                                            time.sleep(5)
                                            
                                            try:
                                                # Clique só dentro do Chrome via Playwright (não usa mouse global do Windows)
                                                print("  -> Clicando em Confirmar no iframe (CDP)...")
                                                iframe = nova_aba.frame_locator("#ifrSubFrm")
                                                btn_cf = iframe.locator("button.btn-primary:has-text('Confirmar')")
                                                if btn_cf.count() > 0:
                                                    btn_cf.first.click(timeout=15000)
                                                    print("  [v] Clique no botão Confirmar (iframe)")
                                            except Exception as e:
                                                print(f"     Clique no iframe falhou: {e}")
                                            
                                            # Aguarda Cloudflare processar o clique
                                            print("  [...] Aguardando Cloudflare (5s)...")
                                            time.sleep(5)
                                            
                                            # TAB + Enter só na aba do navegador (não no restante do Windows)
                                            print("  -> TAB x4 + Enter na aba do processo...")
                                            try:
                                                for i in range(4):
                                                    nova_aba.keyboard.press("Tab")
                                                    time.sleep(0.3)
                                                print("     TABs enviados (CDP)")
                                                time.sleep(0.5)
                                                nova_aba.keyboard.press("Enter")
                                                print("  [v] Enter enviado (CDP)")
                                                
                                                # Aguarda um pouco para o alert aparecer
                                                time.sleep(1)
                                                
                                                # Tenta aceitar o alert se aparecer
                                                try:
                                                    nova_aba.wait_for_event("dialog", timeout=3000)
                                                except:
                                                    pass  # Se não aparecer em 3s, continua
                                                
                                                confirmado = True
                                                
                                            except Exception as e:
                                                print(f"     Erro TAB/ENTER: {e}")
                                            
                                            # Aguarda confirmacao
                                            print("  [...] Aguardando confirmacao (20s)...")
                                            print("     >>> SE NAO CONFIRMAR, CLIQUE MANUALMENTE! <<<")
                                            time.sleep(20)
                                            
                                            # Processa a tabela de eventos e baixa PDFs do evento 1
                                            print("\n  [>] Processando tabela de eventos e baixando PDFs...")
                                            try:
                                                baixar_e_transcrever_pdfs_evento1(nova_aba, numero_processo)
                                            except Exception as e:
                                                print(f"  [!] Erro ao processar tabela: {e}")
                                            
                                            processos_sucesso += 1
                                            print(f"  [OK] Processo {processos_sucesso}/{max_downloads} processado!")
                                            if processos_sucesso >= max_downloads:
                                                print(f"\n  [LIMITE] {max_downloads} downloads atingido — encerrando.")
                                            break
                                
                                if not confirmado:
                                    print(f"  [!] Timeout ({max_espera}s)")
                                    print("     CLIQUE MANUALMENTE NO BOTAO CONFIRMAR!")
                                    print("     Aguardando 30s para clique manual...")
                                    time.sleep(30)
                            else:
                                print("  [!] Botao 'Acesso integra' nao encontrado")
                            
                            # Aguarda um pouco antes de fechar
                            time.sleep(2)
                            
                            # Fecha a aba e volta para a lista
                            print("  -> Fechando aba...")
                            try:
                                nova_aba.close()
                            except:
                                pass
                            
                            page.bring_to_front()
                            time.sleep(1)
                            
                            if processos_sucesso >= max_downloads:
                                break
                            if processos_sucesso > 0:
                                lote_size = 3
                                if processos_sucesso % lote_size == 0:
                                    pausa_lote = delay_entre_processos * 3
                                    print(f"\n  [LOTE] {processos_sucesso} processos baixados — pausa de {pausa_lote}s (lote concluído)...")
                                    _pausa_com_keepalive(page, pausa_lote)
                                else:
                                    print(f"\n  [PAUSA] Aguardando {delay_entre_processos}s...")
                                    _pausa_com_keepalive(page, delay_entre_processos)
                        else:
                            print("  [!] Link do processo não encontrado")
                    
                except Exception as e:
                    print(f"     [!] Erro na linha {i+1}: {e}")
                    continue
            
            if processos_sucesso >= max_downloads:
                break
            
            print(f"     [v] Página {pagina_atual} verificada ({processos_verificados} linhas examinadas no total)")
            
            if processos_verificados >= max_processos:
                print(f"\n  [i] Limite de {max_processos} linhas atingido na página {pagina_atual}.")
                print(f"      Aumente o limite no formulário para percorrer mais páginas.")
                break

            # Ainda há linhas “de saldo”: tenta DataTables Próximo (data-dt-idx="next")
            try:
                print(f"\n  -> Buscando botão Próximo (página {pagina_atual} → {pagina_atual + 1})...")
                if _clicar_proximo_datatable_eproc(page):
                    pagina_atual += 1
                    print(f"  [v] Paginação OK — carregada página {pagina_atual}")
                else:
                    print("\n  [i] Última página alcançada (Próximo indisponível ou desabilitado)")
                    break
            except Exception as e:
                print(f"\n  [!] Erro ao navegar para próxima página: {e}")
                break
        
        # Resumo final
        print(f"\n  {'='*50}")
        print(f"  [STATS] RESUMO:")
        print(f"     -> Processos verificados: {processos_verificados}")
        print(f"     -> Processos com sucesso: {processos_sucesso}")
        print(f"  {'='*50}")
        
        if processos_sucesso == 0:
            print(f"\n  [!] Nenhum processo corresponde aos critérios:")
            if dt_inicio and dt_fim:
                print(f"     [DATE] Data: {data_inicio} até {data_fim}")
            elif dt_inicio:
                print(f"     [DATE] Data: a partir de {data_inicio}")
            elif dt_fim:
                print(f"     [DATE] Data: até {data_fim}")
            if autor:
                print(f"     [USER] Autor: {autor}")
            print(f"     [i] Foram examinadas {processos_verificados} linha(s); aumente o limite no formulário se a data for de processo em páginas mais antigas.")
        
        return processos_sucesso > 0
        
    except Exception as e:
        print(f"\n[X] Erro ao filtrar tabela: {e}")
        import traceback
        traceback.print_exc()
        return False

def abrir_eproc_com_cookies(
    url_consulta: str,
    cookies_file: str = "cookies.json",
    numero_oab: str = "",
    classe_processual: str = ""
):
    """
    Abre o site do eproc importando cookies de um arquivo JSON e preenche o formulário
    
    [!] NOTA: Este método pode não funcionar se o 2FA estiver ativo,
    pois os cookies podem expirar rapidamente.
    
    Args:
        url_consulta: URL da página de consulta
        cookies_file: Caminho para o arquivo JSON com os cookies
        numero_oab: Número da OAB para consulta
        classe_processual: Classe processual (deixe vazio se não quiser preencher)
    """
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            channel="chrome",
            args=["--disable-blink-features=AutomationControlled"]
        )
        
        page = browser.new_page()
        page.set_viewport_size({"width": 1920, "height": 1080})
        
        # Carrega os cookies se o arquivo existir
        if os.path.exists(cookies_file):
            print(f"📥 Carregando cookies de: {cookies_file}")
            with open(cookies_file, 'r', encoding='utf-8') as f:
                cookies = json.load(f)
            
            domain = "eproc1g.tjsp.jus.br"
            page.goto(f"https://{domain}")
            page.context.add_cookies(cookies)
            print(f"[v] Cookies importados: {len(cookies)} cookies")
        else:
            print(f"[!] Arquivo de cookies não encontrado: {cookies_file}")
        
        print(f"[NET] Navegando para página de consulta...")
        page.goto(url_consulta, wait_until="networkidle", timeout=60000)
        time.sleep(2)
        
        # Preenche o formulário
        preencher_formulario_consulta(page, numero_oab, classe_processual)
        
        print("\n[OK] Consulta realizada!")
        print("[...] Navegador permanecerá aberto (Ctrl+C para sair)")
        
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[STOP] Fechando navegador...")
        
        browser.close()

def _coerce_bool_json(val, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "sim", "on"):
        return True
    if s in ("0", "false", "no", "nao", "off"):
        return False
    return default


def executar_automacao_a_partir_de_json(caminho_json: str) -> None:
    """
    Carrega os mesmos campos enviados pelo formulário web e inicia abrir_chrome_real_cdp.
    Chaves: numero_oab, classe_processual, data_inicio, data_fim, autor, max_processos.
    Opcionais: usuario, senha (Keycloak — se ambos preenchidos, login automático).
    Opcional: headless (bool, padrão False) — repassa --headless=new ao Chrome deste fluxo CDP.
              Cloudflare bloqueia headless; manter False na maioria dos casos.
    Opcional: login_automatico (bool, padrão True) — se False, força headless=False e ignora usuario/senha (login manual na janela).
    Opcional: max_downloads (int, padrão 5) — quantos processos baixar antes de encerrar.
    Opcional: delay_entre_processos (int, padrão 15) — segundos de espera entre processos para evitar bloqueio.
    """
    with open(caminho_json, encoding="utf-8") as f:
        cfg = json.load(f)
    try:
        max_p = int(cfg.get("max_processos", 5000) or 5000)
    except (TypeError, ValueError):
        max_p = 5000
    try:
        max_dl = int(cfg.get("max_downloads", 5) or 5)
    except (TypeError, ValueError):
        max_dl = 5
    try:
        delay_proc = int(cfg.get("delay_entre_processos", 15) or 15)
    except (TypeError, ValueError):
        delay_proc = 15
    login_auto = _coerce_bool_json(cfg.get("login_automatico"), True)
    headless = _coerce_bool_json(cfg.get("headless"), False)
    usuario_c = str(cfg.get("usuario", "") or "").strip()
    senha_c = "" if cfg.get("senha") is None else str(cfg.get("senha"))
    if not login_auto:
        headless = False
        usuario_c = ""
        senha_c = ""
    abrir_chrome_real_cdp(
        numero_oab=str(cfg.get("numero_oab", "") or "").strip(),
        classe_processual=str(cfg.get("classe_processual", "") or "").strip(),
        data_inicio=str(cfg.get("data_inicio", "") or "").strip(),
        data_fim=str(cfg.get("data_fim", "") or "").strip(),
        autor=str(cfg.get("autor", "") or "").strip(),
        max_processos=max_p,
        usuario=usuario_c,
        senha=senha_c,
        headless=headless,
        max_downloads=max_dl,
        delay_entre_processos=delay_proc,
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("[!] Uso: python eproc_browser.py <parametros.json>")
        print("    O JSON deve conter: numero_oab, classe_processual, data_inicio, data_fim, autor, max_processos")
        print("    Opcional: usuario, senha (login Keycloak automático se ambos informados)")
        print("    Opcional: headless (true/false; padrão true — Chrome sem janela neste fluxo CDP)")
        print("    Opcional: login_automatico (false = janela visível, ignora usuario/senha; login manual)")
        print("    (mesmo formato usado pelo servidor ao disparar a automação a partir do formulário)")
        sys.exit(1)
    executar_automacao_a_partir_de_json(sys.argv[1])