# TXB — Taberna Xclipse Bot

Bot de Discord que roda **sozinho no GitHub Actions**, sem servidor e sem celular ligado.
A cada 5 minutos o GitHub acorda o bot, ele confere o servidor, faz o trabalho e salva o estado (criptografado).

## O que ele faz

| Módulo | O que faz |
|---|---|
| **Entrada** | Dá o cargo de membro (`MMB`) e o primeiro nível (Viajante) a todo mundo que está no servidor ou entra. Bots são ignorados. |
| **Níveis** | Conta mensagens nos canais de XP e troca o cargo de nível (Viajante → Lenda). Os níveis são só cosméticos: use o `MMB` para liberar canais. Só olha **quem** escreveu e **quando**; o texto nunca é lido nem guardado. |
| **Vídeos** | Lê o feed público de cada YouTuber (sem chave de API) e avisa vídeo novo no canal de vídeos. Descobre sozinho se o YouTuber é **da Taberna** ou **de fora** pelo cargo que o dono do ID tem no servidor, e usa a mensagem de cada um. |
| **Histórico de ban/mute** | Quando alguém é banido, desbanido ou mutado (timeout), posta uma ficha no canal privado de registros e guarda ID, @usuário, nome de exibição, apelido, motivo, quem aplicou e data. Se o mesmo ID aparecer com outro nome, a ficha avisa. **Não bane ninguém sozinho.** |
| **Reddit** | Avisa posts do subreddit configurado que citem as palavras-chave (padrão: `xclipse`). Posta no mesmo canal dos vídeos (`reddit.channel_id`). |

## Limites (importante)

- O bot aparece **offline** no Discord e **não tem comandos de barra**. Ele só trabalha quando o GitHub o executa.
- Tudo chega com **até ~10 min de atraso** (e o agendamento do GitHub às vezes atrasa mais). Quem entra no servidor só recebe o `MMB` na próxima execução: deixe a Recepção visível para todos e libere o resto só para o `MMB`.
- **Reddit pode não funcionar.** O Reddit costuma bloquear leitura sem login vinda de servidores de nuvem como o GitHub. Se bloquear, o log mostra `[reddit] o Reddit recusou a leitura (HTTP 403)` e o resto continua normal.
- Não existe IP: o Discord não entrega IP de ninguém a bots. O histórico é por ID.
- O registro de auditoria do Discord só guarda 45 dias. Ocorrências mais antigas que isso, de antes do bot, não aparecem.

## Instalação

1. **Criar o bot**: https://discord.com/developers/applications → sua aplicação → aba *Bot*.
   - Copie o token (*Reset Token*).
   - Em *Privileged Gateway Intents*, ligue **Server Members Intent** (precisa para dar o `MMB` a quem entra). Os outros dois ficam desligados.
2. **Convidar o bot** (se ainda não convidou): `https://discord.com/oauth2/authorize?client_id=1580797346948587582&scope=bot&permissions=309506198656`
3. **Ordem dos cargos**: em *Configurações do servidor → Cargos*, arraste o cargo do bot para **acima do `MMB` e dos 10 cargos de nível** (senão o Discord não deixa ele dar os cargos). Dê ao bot acesso aos canais privados (registros).
4. **Subir o código** com o Ziptogit. Confira se as pastas ocultas `.github/workflows/bot.yml` e `scripts/` chegaram. Se o `bot.yml` não chegou, crie o arquivo pelo site do GitHub (*Add file → Create new file*) com esse caminho e cole o conteúdo.
5. **Guardar os dois segredos**: no repositório, *Settings → Secrets and variables → Actions → New repository secret*:
   - `DISCORD_TOKEN` = o token do bot.
   - `DATA_KEY` = uma senha **longa e aleatória** (40+ caracteres, de um gerador de senhas de verdade). Ela tranca os dados. Guarde uma cópia num gerenciador de senhas: se perder, os dados criptografados não abrem mais (apague os arquivos `.enc` da pasta `data` e o bot recomeça do zero). **Nunca** coloque essa chave em arquivo, issue ou conversa. Sem `DATA_KEY` o bot nem começa, de propósito.
6. **Primeira execução**: aba *Actions → taberna-bot → Run workflow*. Marque *Log detalhado* só nessa vez, e depois apague a execução (num repositório público o log é público). Depois ele roda sozinho.

## config.json

O arquivo já vem preenchido com os IDs do servidor. O que você pode mexer:

- **Adicionar YouTuber**: acrescente em `videos.creators` uma linha com o ID do Discord e o link do canal:
  `{"discord_id": "123...", "channel": "https://www.youtube.com/@canal"}`
  Não precisa dizer se é da casa ou de fora: o bot olha os cargos `videos.inside_role_id` (da Taberna) e `videos.outside_role_id` (de fora). Quem não tiver nenhum dos dois, ou tiver saído do servidor, usa `videos.default_kind` (padrão `fora`). Se o link `@canal` não funcionar, use o ID do canal (começa com `UC`).
- **Mensagens de vídeo**: em `videos.messages` (`taberna` e `fora`). Variáveis: `{mencao}` (cita o dono do ID no Discord, sem notificar), `{nome}`, `{titulo}`, `{url}`. Se esquecer o `{url}`, o bot coloca o link no fim.
- **Aviso de nível** (canal de anúncios, com menção, GIF sorteado e nível): frases, GIFs e canal em `mensagens.json` (`levelup`). Cada parte tem opções; o bot sorteia uma de cada, sem repetir a anterior. `"combina": {"id": 3}` deixa a opção 3x mais provável quando aquela `id` saiu na parte anterior; `"peso"` muda a chance base. Variáveis: `{mencao}`, `{nivel}`, `{cargo}`, `{nome_cargo}`. O bot precisa das permissões Enviar mensagens e **Anexar arquivos** no canal. Sem `mensagens.json`, vale o texto simples `levels.levelup_message`, com `{id}`, `{nome}` e `{nivel}`. XP e velocidade: `xp_per_message`, `cooldown_seconds` e `thresholds` (XP total de cada nível; cada mensagem dá 15–25 XP, no máximo 1 vez por minuto por pessoa).
- **Reddit**: `reddit.channel_id` já aponta para o canal de vídeos; troque se quiser outro canal. `keywords` aceita várias palavras (ex.: `["xclipse", "exynos"]`) e `message` é o texto (`{sub}`, `{titulo}`, `{autor}`, `{url}`).
- `videos.forum_tags`: só se o canal de vídeos virar um fórum. Deixe vazio; com log detalhado o bot lista `nome = id` das tags.
- Mensagens antigas (antes da primeira execução) não dão XP, e vídeos/posts antigos nunca são avisados: na primeira vez o bot só registra o que já existe.

## Repositório público ou privado

**Público (recomendado):** os minutos do GitHub Actions são ilimitados, então dá para rodar a cada 5 min. Para isso ser seguro:

- O **token** fica só nos Secrets (o GitHub nunca mostra nem deixa ler). O código não tem nada secreto.
- Os **dados** (XP, nomes, histórico de ban/mute) ficam no repositório **criptografados** (AES-256, arquivos `data/*.enc`). Quem olhar vê só lixo ilegível. O texto puro só existe dentro da execução, e o `.gitignore` impede que ele seja enviado.
- O **log** das execuções agendadas não mostra IDs, contagens nem nomes (só avisos de erro). O log detalhado só liga manualmente.
- Com chave errada, a execução falha **antes** de mexer em qualquer dado.

O que continua público, e é inevitável: o código, o `config.json` (IDs do servidor, canais, cargos e dos YouTubers; ID sozinho não dá acesso a nada, mas mostra a estrutura, inclusive a existência do canal privado de registros), os horários dos commits e o tamanho aproximado dos arquivos criptografados. Qualquer versão antiga dos dados criptografados fica no histórico do Git para sempre, então a `DATA_KEY` precisa ser longa e aleatória, e se um dia vazar, troque-a e apague o histórico.

**Privado:** tudo acima continua valendo, mas o plano grátis dá ~2.000 min/mês e cada execução conta pelo menos 1 minuto. Troque o `cron` do `bot.yml` para `*/30 * * * *` (≈1.440 min/mês). 5 ou 15 min estourariam o limite.

Se o repositório público ficar 60 dias sem nenhuma atividade, o GitHub desliga workflows agendados. O bot faz um commit de "sinal de vida" a cada 7 dias sem commits para evitar isso. Se um dia aparecer o aviso do GitHub, é só reativar na aba *Actions*.

## Dados guardados

Em `data/*.enc` (criptografados):
- `state`: por pessoa, XP, nível e horário do último ganho de XP; ponto de leitura dos canais; vídeos e posts já avisados.
- `mod_history`: por ID punido, nomes vistos e ocorrências (tipo, motivo, quem aplicou, data).

Mensagens, anexos e conversas **não** são guardados.

Para ler o histórico no seu computador: `openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -md sha256 -in data/mod_history.enc -out mod_history.json` (pede a `DATA_KEY`). Mais fácil: as fichas no canal privado de registros.

## Testes

`python3 -m unittest discover -s tests -t .` (usa Discord, YouTube e Reddit simulados; não precisa de token).

## Quadro de levels

Crie um canal só de leitura, copie o ID e cole em `quadro.channel_id` no `mensagens.json`. O bot mantém 2 mensagens nele (escada de níveis gerada do `config.json` e quadro de honra com o top 10) e só as edita quando algo muda. Vazio = desligado. (Hoje está desligado por `atualizacoes.json` > `desligados`; o `!rank` e o destaque semanal o substituem.)

## Lançamentos

`lancamentos.json`: `channel_id` do canal e a lista `repos` (`nome` e `repo` no formato `dono/repositorio`). O bot posta cada release nova com o changelog e um botão que leva à página da versão no GitHub do desenvolvedor. Na primeira execução as versões existentes só são marcadas como vistas. Vazio = desligado. Opcional: `GITHUB_TOKEN: ${{ github.token }}` no `env` do workflow aumenta o limite de consultas à API do GitHub.

## Teclado de emojis

Fórum (`teclado.json` → `forum_id`): cada tópico é um teclado. O dono do servidor, quem estiver em `admin_user_ids` ou quem tiver um cargo liberado em `engajamento.json` > `permissoes` responde a uma mensagem que tenha GIF ou imagem com `!moji nome teclado`. O bot reduz a mídia para 64 px, guarda em `emojis/<teclado>/<nome>.gif` e, na execução seguinte, posta o link no tópico do teclado (cria o tópico se não existir). Para usar: segure a mensagem do link, copie o texto e cole no chat. Para remover: apague o arquivo da pasta e o bot apaga a mensagem.

Requisitos: **Message Content Intent** ligado no Portal de Desenvolvedores; o workflow precisa de `git add -A data emojis`; o TXB precisa de Ver canal, Enviar mensagens, Enviar mensagens em tópicos e Criar tópicos públicos no fórum. Pillow e ffmpeg são instalados sozinhos, só quando um comando precisar.

## Canal único de atualizações (opcional)

`atualizacoes.json`: `tags` são etiquetas na 1ª linha das mensagens (aparecem na notificação): 🚀 LANÇAMENTO, 📰 CONTEÚDO (vídeos e Reddit) e 🎉 LEVEL UP. Se `channel_id` estiver preenchido, lançamentos, vídeos, Reddit e level up vão todos para esse canal; vazio, cada um segue no seu canal.

## XP em dobro, destaque semanal e !rank

Tudo em `engajamento.json` (horários no fuso de Brasília):

- `xp_dobrado`: nos dias de `dias` (padrão sexta e sábado, de sexta 00:00 até domingo 00:00) cada mensagem vale `multiplicador` vezes o XP. O bot avisa no `canal_avisos` quando começa e quando acaba.
- `semana`: a semana vai de domingo 00:00 a domingo 00:00. Na segunda ao meio-dia (`anuncio_apos_horas`: 36) o bot anuncia os 3 que mais ganharam XP nos `canais`. Se `cargo_destaque_id` tiver um cargo, ele passa para a vencedora.
- `niveis_thresholds`: XP necessário por nível (vale no lugar do `config.json`; precisa ter o mesmo tamanho que `names`).
- `rank`: qualquer pessoa escreve `!rank` em um dos `canais`; o bot responde marcando quem pediu, com o top 10 e a posição dela, e apaga a resposta depois de `apagar_apos_s` (3600). Cada pessoa só pode pedir de novo depois de `cooldown_s`. Precisa do Message Content Intent.
- `permissoes`: `usuarios` (IDs sempre liberados), `cargos` (ID de DTB, GER, REC) e `comandos` (quais cargos usam `moji` e `vote`). O dono do servidor sempre pode.
