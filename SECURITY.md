# Segurança

Achou uma falha? Conte em particular, pela aba **Security** deste repositório, em **Report a vulnerability**. Não abra uma issue pública.

## O que o Pluribus faz para proteger você

- Não tem servidor, não coleta dados e não abre porta na rede. Os programas do seu PC falam com ele por um canal local, só do seu usuário do Windows.
- As chaves ficam no Gerenciador de Credenciais do Windows, nunca em arquivo, em log ou na tela.
- As IAs das demandas trocam só texto: as ferramentas que rodam comandos ou abrem arquivos ficam desligadas.
- Uma página feita por uma IA abre isolada e sem internet, a não ser que você a ligue naquela janela.
- Nada é gravado no cérebro sem o seu aceite, e cada gravação pode ser desfeita.
- O componente de voz, instalado só quando você pede, vem em versões exatas, com cada arquivo conferido pelo SHA-256.
- Senhas, chaves, cartões e documentos que parecem estar num texto geram um aviso antes de ele sair do PC. É uma ajuda, não uma garantia.
- O instalador é montado pelo GitHub Actions a partir deste código, com cada biblioteca conferida pelo SHA-256.

## O que depende de você

Os terminais são terminais de verdade: a IA que você abre neles pode rodar comandos no seu PC, com as permissões que você der a ela.
E o que você libera para as IAs lerem vai para o serviço de cada uma.
