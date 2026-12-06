# Hookcut

Hookcut é um editor desktop para preparar cortes verticais a partir de vídeos locais ou links compatíveis com yt-dlp. No Windows, a interface usa pywebview e Microsoft Edge WebView2.

## Executável para Windows 11

Baixe `Hookcut.exe` na página de Releases e salve ao lado de `Hookcut.bat` na pasta `Recorte Studio`. O executável contém o runtime Python e abre sem terminal. Deixá-lo nessa pasta mantém os projetos, configurações e exportações já existentes. O FFmpeg continua sendo necessário para baixar, editar e exportar vídeos.

O executável verifica releases novas e pode substituir a si mesmo depois de validar o SHA-256.

## Iniciar pela versão Python

1. Instale Python 3.12 e FFmpeg.
2. Execute `Hookcut.bat`. Na primeira execução ele prepara o ambiente Python; depois inicia a janela sem deixar um terminal aberto.
3. O aplicativo guarda projetos, cache e exportações na pasta local da instalação.

O ícone e os arquivos do projeto estão em `frontend/`. O código Python está em `backend/`.

## Atualizações

O Hookcut consulta a release pública mais recente de `beatsbyteezo-creator/hookcut`. Quando encontra uma versão nova, mostra uma janela central com o progresso. O atualizador valida o SHA-256 e substitui somente os arquivos do aplicativo. Projetos, exportações, modelos, configurações e o ambiente Python ficam no computador.

As releases oficiais são preparadas pelo workflow `Release Hookcut` quando uma tag `v*` é publicada.

## Privacidade

O repositório contém o código e os recursos da interface. Vídeos, projetos pessoais, ambientes virtuais, bancos locais e modelos de IA não devem ser publicados.
