# Compras: ler nota por foto (Odoo 18)

Fotografe a nota do fornecedor e receba o **pedido de compra** já preenchido com fornecedor, produtos, quantidades, medidas e preços. Você confere ao lado da foto e confirma.

*Odoo 18 add-on that turns a photo of a Brazilian supplier note into a draft purchase order. Everything runs on your own server: no cloud, no API key. The interface is in Portuguese.*

![Revisão da nota ao lado da foto](static/description/revisao.jpg)

> As telas usam uma loja, um fornecedor e uma nota fictícios.

## O que faz

- Botão **Ler nota** na lista de Compras e dentro do pedido. No celular, abre a câmera; no computador, a webcam ou um arquivo salvo.
- Aceita JPG, PNG, WEBP, **HEIC/HEIF (iPhone)**, AVIF, TIFF, BMP, GIF e **PDF** (até 4 páginas), com até 25 MB.
- Lê os itens e **confere a conta**: quantidade × preço de cada linha e a soma contra o total impresso. Quando fecha, você vê a confirmação; quando não, o aviso.
- Entende notas **simples e complexas**: um item por linha ou espalhado em várias, colunas de imposto no meio, papel curvado, nota separada em partes com totais parciais e segunda via no mesmo papel.
- Quando a nota traz o **preço unitário já com imposto** de cada item, usa esse preço, e a soma bate com o valor cobrado.
- **Várias folhas ou nota comprida:** envie até 6 fotos de uma vez. Pela marcação "Folha 1/2", ele junta os itens na ordem e avisa se faltou alguma.
- **Reconhece o fornecedor** pelo CNPJ (inclusive o da chave de acesso), pelo nome no cabeçalho, por notas já lançadas e pelo que você costuma comprar de cada um.
- **Adivinha o que saiu mal escrito** com o cadastro e as últimas compras: `BRHMA` vira Brahma, e um preço lido pela metade é comparado com o preço habitual.
- Usa a **medida da última compra** (dúzia, fardo, caixa) cujo preço mais se parece com o da nota, e avisa quando o preço mudou muito.
- **Aprende com as correções**: o produto que você escolheu para um texto vale para a próxima nota daquele fornecedor.
- **Foto ruim?** Diz o motivo e deixa escolher entre tirar outra ou editar manualmente. A nova foto se soma à anterior, em vez de substituí-la.
- Avisa se a mesma nota já foi lançada e mostra impostos cobrados fora dos itens, que você pode somar no preço.

O resultado é um pedido de compra comum, em rascunho, com a foto anexada. Nada é confirmado sozinho.

![Aviso de foto borrada](static/description/foto_ruim.jpg)

## Instalação

1. Na pasta de addons do servidor:

   ```
   git clone https://github.com/EdnilsonMonteiro/purchase_receipt_scanner.git
   ```

2. Reinicie o Odoo, atualize a lista de aplicativos e instale **Compras: ler nota por foto**. A única dependência é o módulo Compras.
3. **Baixe o leitor (obrigatório, uma vez).** Entre como administrador e vá em **Compras > Configuração > Definições > Ler nota por foto > Baixar no servidor**.

![Download nas configurações](static/description/configuracao.jpg)

### Sobre o download

O modelo não vem no repositório. O botão baixa cerca de 160 MB e ocupa 420 MB no disco do **servidor**:

| O quê | De onde | Licença |
|---|---|---|
| Modelo PP-OCRv6 small (30 MB) | ModelScope, RapidAI/RapidOCR | Apache-2.0 |
| onnxruntime | PyPI | MIT |
| opencv-python-headless | PyPI | Apache-2.0 |
| numpy | PyPI | BSD-3-Clause |
| rapidfuzz | PyPI | MIT |
| pillow | PyPI | MIT-CMU |
| pillow-heif (inclui libheif e outros codecs, com licenças próprias) | PyPI | BSD-3-Clause |
| pypdfium2 (inclui o PDFium) | PyPI | BSD-3-Clause / Apache-2.0 |

- Só quem tem o acesso **Administração: Definições** consegue baixar ou remover. O servidor recusa os demais, mesmo fora da tela.
- As versões são fixas e cada arquivo é conferido por SHA-256.
- Tudo fica em `<data_dir>/purchase_receipt_scanner`. O Python do Odoo não é alterado, e **Remover do servidor** apaga tudo.
- A pasta vale para todos os bancos do mesmo servidor.

**Servidor sem internet:** em uma máquina com o mesmo sistema e a mesma versão do Python, rode `python3 engine/baixar.py PASTA` e copie a pasta para `<data_dir>/purchase_receipt_scanner`.

### Atualizar

Rode `git pull` na pasta do módulo, atualize com `odoo -d BANCO -u purchase_receipt_scanner --stop-after-init` e reinicie o Odoo. Quando a nova versão precisar de outro leitor, a tela avisa e o administrador clica em **Baixar no servidor** de novo.

## Onde cada coisa roda

| Cenário | Como fica |
|---|---|
| O Odoo roda no próprio computador | O mesmo computador baixa o leitor e lê as notas. |
| Um servidor e várias pessoas na rede ou na internet | Só o servidor baixa e lê. Computadores e celulares apenas enviam a foto pelo navegador. |

As notas entram em uma fila e são lidas uma por vez, em um processo separado, para não travar o Odoo.

JPG, PNG e WEBP vão direto para a leitura. Os outros formatos são convertidos para JPEG: pelo próprio navegador, quando ele sabe abrir o arquivo, ou pelo servidor, uma única vez. Medido no servidor: 0,3 a 0,9 s e 70 a 170 MB de memória; uma foto HEIC de 48 megapixels levou 1,7 s e 600 MB, só durante a conversão.

Se as tarefas automáticas estiverem desligadas (`max_cron_threads = 0`), a leitura acontece no próprio pedido do navegador.

**Câmera:** no celular, *Tirar foto* funciona também em endereço `http`. A webcam do computador só abre em `https` ou em `localhost`, por regra dos navegadores; fora disso, use uma foto salva.

## Requisitos

- Odoo 18.0, Python 3.10 ou mais novo, com `pip` disponível no servidor.
- Processador x86-64 ou ARM64. Não usa placa de vídeo.
- Cerca de 1 GB de memória livre durante a leitura, que leva de 5 a 40 segundos conforme a foto e o processador. Em **Núcleos usados na leitura** dá para limitar o uso.

## Quanto acerta

Medido em 32 fotos reais de notas de fornecedores de bebidas, conferidas à mão (as fotos não são públicas):

- Fotos normais: **93%** dos itens com quantidade, preço e total certos.
- Fotos difíceis (amassadas, cortadas, desfocadas): **cerca de 10%**. Tire outra foto ou digite.
- Quando a tela diz que a soma bate, estava tudo certo em 14 de 14 notas.
- Produto certo na primeira sugestão: 87% a 90%.

São poucas notas, quase todas do mesmo ramo: no seu negócio o número pode ser outro. **Confira sempre antes de confirmar o pedido.**

## Privacidade

A foto e os dados da compra ficam no seu servidor. A internet só é usada no download do leitor.

## Para quem desenvolve

- `engine/` é o leitor, sem dependência do Odoo: `ocr.py` (texto da foto), `nota.py` (itens e conta), `fornecedor.py`, `produtos.py`, `qualidade.py`, `converter.py` (HEIC, PDF e outros para JPEG), `ler.py` (entrada e saída em JSON) e `baixar.py`.
- `reader.py` liga o Odoo a esse processo; `models/purchase_scan.py` tem a fila, a revisão e a criação do pedido.
- Testes: `odoo -d BANCO -u purchase_receipt_scanner --test-tags /purchase_receipt_scanner --stop-after-init`

## Licença

[LGPL-3](LICENSE). `engine/ocr.py` adapta o pós-processamento do [RapidOCR](https://github.com/RapidAI/RapidOCR) e usa os modelos do [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), ambos Apache-2.0.
