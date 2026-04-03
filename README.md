# Projeto Eproc - Playwright

Projeto Python para automatizar consultas no site do eproc-TJSP usando Playwright.

## 🎯 Estratégia Recomendada: Contornar o 2FA

O eproc-TJSP tem um sistema de 2FA muito restritivo que valida:
- Sessão (cookies)
- Navegador / fingerprint
- IP
- Dispositivo
- Horário exato
- Tentativas anteriores

**✅ Solução Profissional:** NÃO automatize o login. Faça login manual uma vez e reutilize a sessão.

## Requisitos

- Python 3.8 ou superior
- pip (gerenciador de pacotes Python)
- Google Chrome instalado

## Instalação

1. Instale as dependências do projeto:
```bash
pip install -r requirements.txt
```

2. Instale os navegadores do Playwright:
```bash
playwright install
```

Ou instale apenas o Chromium:
```bash
playwright install chromium
```

## 🚀 Uso (Método Recomendado)

### Passo 1: Login Manual (Uma Vez)

1. **Abra o Chrome manualmente**
2. **Faça login no eproc** (com 2FA se necessário)
3. **Desative o 2FA** se possível (configurações do eproc)
4. **Feche o Chrome completamente**

### Passo 2: Executar o Script

```bash
python eproc_browser.py
```

O script irá:
- ✅ Usar o perfil real do Chrome (com sessão válida)
- ✅ Abrir a página de consulta
- ✅ Preencher automaticamente o formulário:
  - Selecionar "OAB" no dropdown
  - Preencher número da OAB (SP124809)
  - Preencher classe processual (se configurada)
  - Marcar "Exibir Baixados"
  - Clicar em "Consultar"

## ⚙️ Configuração

Edite as variáveis no final de `eproc_browser.py`:

```python
NUMERO_OAB = "SP124809"  # Seu número da OAB
CLASSE_PROCESSUAL = ""   # Deixe vazio ou preencha (ex: "Busca e Apreensão")
```

## 🔧 Como Funciona

O script usa `launch_persistent_context` que:
- ✅ Reutiliza o perfil REAL do Chrome
- ✅ Mantém cookies, sessões e configurações
- ✅ Contorna o 2FA porque a sessão já foi validada manualmente
- ✅ Usa o Chrome instalado (não Chromium)

## ⚠️ Importante

1. **Chrome DEVE estar fechado** antes de executar o script
2. **Faça login manual primeiro** (uma vez é suficiente)
3. **Não tente automatizar o login** - isso causa bloqueio do 2FA
4. **Sincronize o relógio do Windows** se tiver problemas:
   ```bash
   w32tm /resync
   ```

## 🐛 Troubleshooting

### Erro: "Perfil do Chrome não encontrado"
- Execute `python encontrar_perfil_chrome.py` para localizar o perfil
- Verifique se o Chrome está instalado

### Erro: "Chrome já está em uso"
- Feche TODAS as janelas do Chrome
- Verifique no Gerenciador de Tarefas se há processos `chrome.exe` rodando
- Encerre todos os processos do Chrome

### Campo "Número OAB" não é encontrado
- Aguarde a página carregar completamente
- Verifique se a URL de consulta está correta
- O script tenta múltiplos métodos de localização automaticamente

### 2FA continua pedindo código
- Faça login manual novamente no Chrome
- Aguarde alguns minutos antes de tentar novamente
- Verifique se o relógio do Windows está sincronizado

## 📝 Estrutura do Projeto

```
Eproc/
├── eproc_browser.py          # Script principal (use este)
├── exportar_cookies.py       # Exporta cookies (método alternativo)
├── encontrar_perfil_chrome.py # Localiza perfil do Chrome
├── cookies.json              # Cookies exportados (se usar método alternativo)
├── requirements.txt          # Dependências
└── README.md                 # Este arquivo
```

## 💡 Dicas

- **Não automatize o login**: Faça manualmente e reutilize a sessão
- **Mantenha o Chrome fechado**: Quando não estiver usando o script
- **Use o método do perfil**: É mais confiável que cookies exportados
- **Sincronize o relógio**: Problemas de 2FA podem ser causados por relógio desatualizado

## 🔒 Segurança

- O script usa o perfil do Chrome local (não envia dados para servidores externos)
- Cookies e sessões ficam no seu computador
- Não armazene senhas no código

## 📚 Referências

- [Playwright Documentation](https://playwright.dev/python/)
- [Eproc-TJSP](https://eproc1g.tjsp.jus.br)
