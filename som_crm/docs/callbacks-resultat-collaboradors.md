# Retorn del resultat al col·laborador

Les oportunitats amb **Collaborator integration** i **External lead ID** poden
notificar el resultat al sistema d'origen. El retorn és opcional per integració
i independent de l'API d'[entrada de leads](api-leads-collaboradors.md).

## Activació

Instal·lar les dependències de `som_crm` a l'entorn Python d'Odoo:

```bash
python -m pip install -r som_crm/requirements.txt
```

El client HTTP de sortida utilitza `aiohttp` per aplicar el timeout total.

1. Actualitzar `som_crm` a `16.0.1.3.1`.
2. Com a administrador, obrir **CRM → Configuració → Collaborator integrations**.
3. A **Result callback**, informar una URL HTTPS de confiança, el mètode `POST`
   i el **Bearer token** que proporciona el col·laborador.
4. Habilitar **Enable result callbacks**.

El cron **Som - Send collaborator lead results** s'activa amb l'actualització
i processa fins a cinc notificacions per execució, cada minut. No s'envien
resultats retroactius d'oportunitats tancades abans d'activar el retorn.

## Contracte de sortida

```http
POST /configured-callback-path
Content-Type: application/json
Authorization: Bearer <outbound-token>
Idempotency-Key: <stable-event-key>
```

```json
{
  "zoho_deal_id": "0000123",
  "stage": "lost",
  "closing_date": "2026-12-01",
  "closing_reason": "Offer declined"
}
```

| Camp | Valor |
| --- | --- |
| `zoho_deal_id` | `id_external_lead`, conservant el text i els zeros inicials |
| `stage` | `won` en passar a una etapa `is_won`; `lost` en passar a `active = false` |
| `closing_date` | Data UTC de `date_closed`, en format `YYYY-MM-DD` |
| `closing_reason` | `"Guanyat"` si és guanyada; si és perduda, nom del motiu informat o `""` si no n'hi ha |

El payload queda fixat quan es tanca l'oportunitat. Els reintents no canvien
la data, el motiu ni la clau d'idempotència. Canviar el nom del motiu de pèrdua
o editar l'oportunitat posteriorment tampoc no modifica l'esdeveniment.
El literal `"Guanyat"` s'aplica a les notificacions noves i no es tradueix.
Les notificacions generades amb el contracte anterior conserven el valor desat.

Arxivar una oportunitat guanyada genera un nou `lost`, encara que l'etapa
continuï sent guanyada. Reobrir en una etapa no guanyada no notifica cap estat
intermedi; tornar-la a tancar genera un nou esdeveniment. Reactivar-la mentre
continua en una etapa guanyada torna a comunicar `won`.
Les edicions sense canvi de resultat i els
canvis entre dues etapes guanyades no dupliquen notificacions.

## Errors, ordre i reintents

Només els HTTP `2xx` dins del termini confirmen la recepció. No se segueixen redireccions.
Els errors HTTP, de configuració i de xarxa es reintenten fins a cinc intents,
amb esperes d'1, 5, 15 i 60 minuts. Hi ha un únic timeout de **10 segons totals
per crida**, incloent-hi connexió, enviament, capçaleres i recepció del cos complet.
Si s'esgota, es registra `timeout` i es continua amb la cua; s'apliquen els
reintents habituals amb la mateixa `Idempotency-Key`.

Les notificacions s'envien en ordre per integració i ID extern. Una notificació
pendent o fallida bloqueja les posteriors del mateix lead, però no les d'altres
leads. Des de **CRM → Configuració → Collaborator result callbacks**, els
responsables CRM i administradors poden consultar-ne l'estat i prémer **Retry**
quan una notificació ha esgotat els intents.

Des de la fitxa de l'oportunitat, el botó **Integracions** mostra el nombre de
callbacks i obre la mateixa llista filtrada per aquella oportunitat. Només es
mostra quan hi ha **Collaborator integration** i l'usuari té accés als callbacks
(responsables CRM i administració), també si encara no n'hi ha cap.

L'enviament és **com a mínim una vegada**, no exactament una: una interrupció
després de la recepció remota i abans de confirmar la transacció local pot
provocar un reenviament. El receptor ha de deduplicar per `Idempotency-Key`.
El botó **Retry** conserva aquesta clau.

Deshabilitar el retorn o arxivar la integració pausa l'enviament pendent.
Mentre el retorn està deshabilitat no es generen esdeveniments nous; una
integració arxivada amb el retorn habilitat els continua acumulant.
Deshabilitar només l'entrada de leads no bloqueja els resultats dels existents.
La URL i el token utilitzats són els configurats en el moment de l'enviament,
de manera que es poden corregir o rotar abans de reintentar.

## Depuració de l'última crida

Cada callback mostra les pestanyes **Last request** i **Last response**:

- URL i mètode utilitzats en l'últim intent, payload JSON formatat, data i durada.
- Codi HTTP, tipus de contingut i cos de la resposta, també quan és un error HTTP.
- Indicadors de resposta truncada o de lectura incompleta.

La llista de callbacks inclou l'oportunitat (`lead_id`). El cos de resposta es
mostra amb JSON indentat quan és vàlid, també en les respostes ja desades.
El text original es conserva; si no és JSON vàlid, es mostra sense transformar.

Només es conserva l'últim intent, sense historial addicional. Canviar la
configuració no modifica aquestes dades. El botó **Retry** les conserva fins
que s'executa el nou intent; aleshores se substitueixen. Si el nou intent falla
sense resposta, s'esborra la resposta anterior i el codi HTTP queda a zero.
Els callbacks que encara no s'han intentat no tenen dades de petició desades.

Es conserven els primers 64 KiB del cos rebut, amb un indicador si se supera
el límit. Aquest límit afecta el que es desa, no el termini: la resposta
completa s'ha de rebre dins dels mateixos 10 segons, també si arriba lentament
o supera els 64 KiB. No hi ha cap timeout separat per als diagnòstics.

El token de sortida conegut s'oculta si apareix a les dades de
diagnòstic, també en les representacions JSON i URL escapades habituals.
El cos es mostra com a text, sense interpretar HTML. Pot contenir dades
personals o altra informació sensible retornada pel col·laborador.

La captura del cos és diagnòstica: un HTTP `2xx` continua confirmant la recepció
si es produeix un error de lectura que no sigui de timeout.
En canvi, si s'esgota el termini total, la crida queda pendent de reintent,
encara que ja s'haguessin rebut capçaleres `2xx`. La clau d'idempotència permet
al col·laborador evitar duplicar una operació que ja hagués acceptat.

Per reproduir la petició manualment, copiar el JSON a `payload.json` i fer servir
la URL desada, el token de la integració i la mateixa clau de l'esdeveniment:

```bash
curl --request POST "$CALLBACK_URL" \
  --header "Authorization: Bearer $CALLBACK_TOKEN" \
  --header "Idempotency-Key: $EVENT_KEY" \
  --header 'Content-Type: application/json' \
  --data-binary @payload.json
```

La prova manual no actualitza l'estat del callback a Odoo.

## Seguretat i verificació

Només administració pot llegir o modificar la configuració de retorn.
La URL no admet credencials incrustades ni fragments. Administració és
responsable de seleccionar un destí de confiança; la validació HTTPS no és
un filtre d'adreces de xarxa internes.

El token de sortida és independent de la clau d'entrada i s'ha de conservar
recuperable per autenticar les peticions: el camp emmascarat **no implica
xifratge a la base de dades**. Cal protegir la base de dades i les còpies.
No es desen còpies del token de sortida ni excepcions HTTP completes a les
dades de diagnòstic. El client no hereta autenticació `.netrc` ni proxies de les
variables d'entorn (`trust_env=False`) i valida els certificats TLS.

Els tests amb el tag `som_crm_partner_callback` cobreixen models, permisos,
payloads, transicions, rollback, errors, reintents i ordre. Les proves de
timeout (`som_crm_partner_callback_deadline`) utilitzen un servidor HTTP local
amb capçaleres o cossos lents, fragments incomplets i respostes grans;
la resta simula el transport.
Abans d'activar-ho en producció, cal verificar la recepció i la
deduplicació amb l'endpoint de proves del col·laborador.
