# -*- coding: utf-8 -*-
"""
Servidor Flask para interface web do EPROC Browser
Fornece uma API REST para executar o script eproc_browser.py
"""
from flask import Flask, render_template, jsonify, request
from flask_cors import CORS
import subprocess
import threading
import json
import os
import sys
import tempfile

app = Flask(__name__, template_folder='templates', static_folder='static')
CORS(app)

# Evita crescimento infinito da lista na memória (cada linha do script)
MAX_LOG_LINES = 3000

# Estado global para rastrear execução
execution_status = {
    "running": False,
    "message": "",
    "logs": [],
    "success": None
}

def run_eproc_script(params):
    """Executa o script eproc_browser.py com os parâmetros fornecidos"""
    global execution_status
    
    execution_status["running"] = True
    execution_status["success"] = None
    if not execution_status.get("logs"):
        execution_status["logs"] = []
    execution_status["message"] = "Iniciando execução..."
    param_path = None

    try:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        eproc_main = os.path.join(base_dir, "eproc_browser.py")

        usuario_raw = params.get("usuario")
        senha_raw = params.get("senha")
        usuario_s = str(usuario_raw or "").strip()
        senha_s = "" if senha_raw is None else str(senha_raw)

        hv = params.get("headless", True)
        if isinstance(hv, str):
            headless_b = hv.strip().lower() in ("1", "true", "yes", "sim", "on")
        else:
            headless_b = bool(hv)

        la = params.get("login_automatico", True)
        if isinstance(la, str):
            login_auto_b = la.strip().lower() in ("1", "true", "yes", "sim", "on")
        else:
            login_auto_b = bool(la)

        if not login_auto_b:
            headless_b = False
            usuario_s = ""
            senha_s = ""

        try:
            max_dl = int(params.get("max_downloads", 5))
        except (TypeError, ValueError):
            max_dl = 5
        try:
            delay_p = int(params.get("delay_entre_processos", 15))
        except (TypeError, ValueError):
            delay_p = 15

        payload = {
            "numero_oab": str(params.get("numero_oab", "") or "").strip(),
            "classe_processual": str(params.get("classe_processual", "") or "").strip(),
            "data_inicio": str(params.get("data_inicio", "") or "").strip(),
            "data_fim": str(params.get("data_fim", "") or "").strip(),
            "autor": str(params.get("autor", "") or "").strip(),
            "max_processos": int(params.get("max_processos", 5000)),
            "max_downloads": max_dl,
            "delay_entre_processos": delay_p,
            "usuario": usuario_s,
            "senha": senha_s,
            "headless": headless_b,
            "login_automatico": login_auto_b,
        }

        fd, param_path = tempfile.mkstemp(suffix=".json", prefix="eproc_params_", dir=base_dir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

        # Sem TTY, o Python bufferiza stdout: o painel web e o pipe só veem saída em blocos
        # (às vezes só o stderr do Node do Playwright/Patchright aparecia primeiro).
        child_env = os.environ.copy()
        child_env["PYTHONUNBUFFERED"] = "1"
        prev_node = (child_env.get("NODE_OPTIONS") or "").strip()
        _nd = "--no-deprecation"
        if _nd not in prev_node:
            child_env["NODE_OPTIONS"] = f"{prev_node} {_nd}".strip() if prev_node else _nd

        # Por padrão espelha no terminal (útil ao rodar server.py). Desligue: EPROC_SERVER_TEE_LOGS=0
        _tee_raw = os.environ.get("EPROC_SERVER_TEE_LOGS", "1").strip().lower()
        tee = _tee_raw not in ("0", "false", "no", "nao", "off")

        process = subprocess.Popen(
            [sys.executable, "-u", eproc_main, param_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=base_dir,
            env=child_env,
        )

        for line in iter(process.stdout.readline, ""):
            if line:
                s = line.strip()
                # Node filho do driver pode não herdar NODE_OPTIONS; evita poluir o painel
                if s.startswith("(node:") and "DeprecationWarning" in s:
                    continue
                execution_status["logs"].append(s)
                if len(execution_status["logs"]) > MAX_LOG_LINES:
                    execution_status["logs"] = execution_status["logs"][-MAX_LOG_LINES:]
                execution_status["message"] = s
                if tee:
                    print(f"[eproc] {s}", flush=True)

        process.wait()

        execution_status["success"] = process.returncode == 0
        execution_status["message"] = "Execução concluída!" if execution_status["success"] else "Erro na execução"

    except Exception as e:
        execution_status["success"] = False
        execution_status["message"] = f"Erro: {str(e)}"
        execution_status["logs"].append(f"[ERRO] {str(e)}")

    finally:
        execution_status["running"] = False
        if param_path:
            try:
                if os.path.exists(param_path):
                    os.unlink(param_path)
            except OSError:
                pass


@app.route('/')
def index():
    """Página principal com o formulário React"""
    return render_template('index.html')


@app.route('/api/execute', methods=['POST'])
def execute():
    """Endpoint para executar o script com os parâmetros do formulário"""
    global execution_status
    
    if execution_status["running"]:
        return jsonify({
            "success": False,
            "message": "Já existe uma execução em andamento"
        }), 400
    
    params = request.json or {}

    # Valida parâmetros obrigatórios
    required_fields = {
        "numero_oab": "Número da OAB",
        "classe_processual": "Classe processual",
        "data_inicio": "Data início",
        "data_fim": "Data fim",
        "autor": "Autor",
        "max_processos": "Limite de processos"
    }
    missing_fields = []
    for key, label in required_fields.items():
        value = params.get(key)
        if value is None or str(value).strip() == "":
            missing_fields.append(label)

    # Validação específica do limite
    try:
        max_processos = int(params.get("max_processos", 0))
        if max_processos < 1:
            missing_fields.append("Limite de processos maior que zero")
    except (TypeError, ValueError):
        missing_fields.append("Limite de processos válido")

    u = str(params.get("usuario", "") or "").strip()
    s = params.get("senha")
    s_str = "" if s is None else str(s)
    la_req = params.get("login_automatico", True)
    if isinstance(la_req, str):
        login_auto_req = la_req.strip().lower() in ("1", "true", "yes", "sim", "on")
    else:
        login_auto_req = bool(la_req)
    if login_auto_req and ((u and not s_str) or (s_str and not u)):
        return jsonify({
            "success": False,
            "message": "Para login automático, preencha usuário e senha juntos; ou desmarque login automático para entrar na janela do Chrome."
        }), 400

    if missing_fields:
        return jsonify({
            "success": False,
            "message": f"Preencha todos os campos obrigatórios: {', '.join(missing_fields)}"
        }), 400
    
    # Atualiza status imediatamente para evitar condição de corrida no frontend
    execution_status["running"] = True
    execution_status["success"] = None
    execution_status["logs"] = ["[INFO] Solicitação recebida. Iniciando automação..."]
    execution_status["message"] = "Em processamento..."

    # Executa em thread separada para não bloquear
    thread = threading.Thread(target=run_eproc_script, args=(params,), daemon=True)
    thread.start()
    
    return jsonify({
        "success": True,
        "message": "Execução iniciada"
    })


@app.route('/api/status', methods=['GET'])
def status():
    """Retorna o status atual da execução"""
    return jsonify(execution_status)


@app.route('/api/classes', methods=['GET'])
def get_classes():
    """Retorna lista de classes processuais disponíveis"""
    classes = [
        "Busca e Apreensao em Alienacao Fiduciaria",
        "Execução de Título Extrajudicial",
        "Ação de Cobrança",
        "Ação de Reintegração de Posse",
        "Ação Monitória",
        "Embargos à Execução",
        "Cumprimento de Sentença",
        "Ação de Rescisão Contratual",
        "Consignação em Pagamento"
    ]
    return jsonify(classes)


if __name__ == '__main__':
    print("\n" + "="*60)
    print("   EPROC BROWSER - Interface Web")
    print("="*60)
    print("\n   Acesse: http://localhost:5000")
    print("\n   Log da automação: painel da página + este terminal (prefixo [eproc]).")
    print("   Para não espelhar no terminal: defina EPROC_SERVER_TEE_LOGS=0 antes de iniciar.")
    print("\n   Pressione Ctrl+C para encerrar")
    print("\n   [i] Reloader do Flask está DESLIGADO: com debug=True ele costumava reiniciar ao")
    print("       detectar arquivos do Patchright em site-packages e MATAR a automação no meio.")
    print("       Para religar (só desenvolvimento do server): EPROC_FLASK_RELOADER=1")
    print("="*60 + "\n")

    _reload = os.environ.get("EPROC_FLASK_RELOADER", "").strip().lower() in (
        "1", "true", "yes", "sim", "on",
    )
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=_reload)
