[English](README.md) · [Русский](README.ru.md) · [Español](README.es.md) · [Français](README.fr.md) · [简体中文](README.zh-CN.md) · [العربية](README.ar.md)

# TolmachEX 2.0.0

**Traducción literaria con glosarios y fichas de personajes**

Traduce libros completos, conserva el vocabulario de una serie y contrasta cada diálogo con el original. Puedes corregir el texto final junto al borrador y elegir modelos locales o una API externa en cada etapa compatible.

[Descargar Portable para Windows 11 x64](https://github.com/Zeeksun/TolmachEX-API-Translate/releases/latest) · [Ollama](https://ollama.com/download) · [WebView2](https://developer.microsoft.com/microsoft-edge/webview2/)

## Hasta un 87,5 % menos de errores de concordancia gramatical

Dos revisores compararon de forma independiente y a ciegas las traducciones del inglés al ruso de **GPT-6 Luna High**. La muestra incluyó 48 escenas de 12 minilibros con un total de 2.707 palabras en inglés.

| Observaciones | Revisor | 1.2.1 | 2.0.0¹ | Reducción |
| --- | :---: | ---: | ---: | ---: |
| Concordancia gramatical | 1 | 8 | **1** | 87,5 % |
| Concordancia gramatical | 2 | 11 | **2** | 81,8 % |
| Problemas graves y críticos | 1 | 18 | **7** | 61,1 % |
| Problemas graves y críticos | 2 | 27 | **17** | 37 % |

Ambos revisores prefirieron la traducción de **2.0.0** en **31 escenas** y la de **1.2.1** en **11**. Discreparon en 6 escenas.

> ¹ Los resultados de 2.0.0 proceden de la versión preliminar beta.17 con fichas de referencia de los personajes. Ambas versiones usaron el mismo glosario. Las cifras se refieren solo a este corpus. Los resultados con fichas automáticas pueden variar.

![Preparar y verificar fichas de personajes](assets/screenshots/05-characters.jpg)

Las capturas muestran un libro ficticio y respuestas simuladas.

## Instalación y primer inicio

En Windows 11 x64 descarga el ZIP Portable y su archivo .sha256 desde la publicación oficial. Comprueba el SHA-256 del ZIP, extrae todo en una carpeta con permisos de escritura y ejecuta `TolmachEX.exe`. Python viene incluido. Instala Microsoft Edge WebView2 Runtime si se solicita. Selecciona tu idioma junto a la versión.

`TolmachEX-v2.0.0-Windows-x64-Portable.zip`

```powershell
Get-FileHash .\TolmachEX-v2.0.0-Windows-x64-Portable.zip -Algorithm SHA256
```

Cierra Portable y copia toda su carpeta. Los libros y traducciones están en data, los ajustes en config y los registros en logs. Protege las copias. Las claves guardadas dependen de la cuenta de Windows y pueden requerir una nueva entrada en otro equipo. Para actualizar desde 1.2.1 usa el botón de actualización tras crear una copia. Consulta `PORTABLE.md` para hacerlo manualmente.

Para actualizar desde 1.2.1, utilice una copia en una ruta corta como `D:\Books\TX`. Así el actualizador anterior podrá limpiar los archivos temporales sin superar el límite de longitud de Windows.

## Tu primer libro

1. Configura los modelos con la guía local o de API y guarda los ajustes. En Inicio elige idiomas y género. Carga un TXT, EPUB, DOCX o PDF con texto seleccionable. Aplica OCR a los escaneos. Se pierden las imágenes y el diseño del PDF. En DOCX, Título 1 separa los capítulos. Comprueba la vista previa.
2. Abre el glosario y prepara la terminología. Revisa nombres, elimina coincidencias erróneas y añade términos. El glosario pertenece a ese libro y par de idiomas. Si quieres, activa las fichas de personajes, prepáralas y revisa las citas antes del borrador.
3. Inicia la traducción por fragmentos con las indicaciones aprobadas. Continuar ejecuta el modo de revisión elegido. Compara original, borrador y texto final en el editor, guarda los cambios, ejecuta los controles de calidad y exporta TXT, PDF o EPUB. Abre el archivo para comprobar los capítulos.

![Tu primer libro](assets/screenshots/01-translated-book.jpg)

## Uso local con Ollama

1. Instala e inicia Ollama. Descarga un modelo de instrucciones con `ollama pull` seguido del nombre del modelo. Comprueba `ollama list` y vuelve a abrir los ajustes. Evita modelos en la nube para trabajar sin conexión. Si no ves modelos, revisa el servicio local del puerto 11434 y las descargas.
2. Elige por separado la preparación y la traducción locales. Usa un modelo de instrucciones para términos y fichas. Reserva TranslateGemma para traducir. Elige un editor y otro modelo para verificar las correcciones. Usa un evaluador de calidad distinto del traductor. Guarda los ajustes.
3. En Portable instala los componentes solicitados para extraer términos o ejecutar pruebas neuronales. La descarga requiere internet y espacio en disco. En Inicio elige Ollama para ambas funciones de las fichas y sigue los pasos del primer libro. Omite las comprobaciones en línea si deseas mantener el texto en tu equipo.

## Traducir mediante una API externa

1. En los ajustes elige API personalizada para preparación y traducción por separado. Indica la URL base (suele acabar en /v1), el identificador exacto del modelo y la clave para cada función. Elige Responses o Chat Completions. El programa añade /responses o /chat/completions. Omite esos sufijos y las claves en la URL.
2. Para comprobaciones opcionales elige un proveedor de la lista o un servicio compatible en la sección de verificación. Indica el modelo y la clave. La verificación del glosario por API personalizada requiere Responses con búsqueda web. Selecciona API en las fichas para usar los perfiles de preparación y verificación. Los proveedores pueden recibir fragmentos y cobrar cada solicitud.
3. Sin Ollama, omite el refinamiento y las pruebas con modelos locales. Guarda los ajustes y prueba un archivo corto. Para 401 o 403 comprueba la clave y los permisos. Para 404 revisa la URL, el formato y el modelo. Para 429 comprueba la cuota o espera antes de reintentar.

El editor tiene un campo de clave de API independiente. Guarda los ajustes. De forma predeterminada las claves duran una sesión.

![Traducir mediante una API externa](assets/screenshots/02-api-settings.jpg)

## Razonamiento, contexto y tiempos de espera

Empieza por el valor predeterminado del proveedor en cada perfil de API. Un esfuerzo de razonamiento mayor puede aumentar el coste y la espera. Enviar un nivel no demuestra que se haya usado. Si se rechaza, usa uno compatible o el predeterminado. Las fichas y el editor también usan el perfil de verificación.

Deja vacía la ventana de contexto para la selección automática. Para una API desconocida se estiman 8192 tokens. Si se rechaza una solicitud larga, introduce el límite real inferior en tokens y reanuda. El programa reserva espacio para la respuesta, recorta el contexto anterior y puede dividir el fragmento en varias solicitudes.

El tiempo de espera de la API de verificación de fichas solo afecta a esa tarea. El modo automático admite 300 segundos o 600 con esfuerzo max. Puedes elegir 300, 600 o 900 segundos. Una solicitud agotada aún puede cobrarse.

## Formato y aplicación

La preparación agrupa nombres repetidos y sugiere traducciones. Abre la propuesta guardada si ya hay un glosario. Compara alternativas y corrige nombres antes de empezar. El progreso de la API está ligado al original y la configuración.

- `exact` — Conserve la grafía exacta del glosario. Es útil para códigos y etiquetas fijas. La comprobación de terminología detecta las variantes que no coinciden.
- `inflectable` — Mantenga la traducción acordada y adapte las terminaciones a la gramática de la frase. Es la opción habitual para los nombres.
- `preferred` — Use la traducción propuesta si encaja en la frase. El modelo puede elegir otra forma según el contexto.

```text
L-04 => Л-04 | exact
Marin Vale => Марин Вейл | inflectable
the beacon => маяк | preferred
```

## Traducir una serie

1. Crea un glosario compartido para la serie y el par de idiomas en el gestor. Selecciónalo antes de preparar el primer libro y sincroniza después. Las traducciones compartidas tienen prioridad en las coincidencias. Corrige la entrada compartida si el error afecta a toda la serie.
2. Al actualizar el glosario compartido se separan términos nuevos y conflictos. Desmarca los términos que solo sirven para este libro y resuelve los conflictos. Previsualiza aparte las aportaciones de las fichas y confirma el traspaso. Se incluye todo el libro aunque haya filtros. Iniciar la traducción no actualiza la serie.
3. En el siguiente libro selecciona el mismo glosario y activa las fichas. Sincroniza términos y fichas, identifica a cada personaje y revisa la gramática heredada. Prevalece el valor compartido salvo que indiques una excepción para el libro. Comprueba los capítulos y separa las identidades dudosas.

![Gestor de glosarios](assets/screenshots/03-glossary-manager.jpg)

## Preparar y verificar fichas de personajes

Carga el original, abre el glosario y activa las fichas de personajes. Elige modelos de preparación y verificación. Prepara los personajes, espera al fin del análisis y revisa la cobertura. Cada borrador agrupa posibles nombres, pronombres y citas. Busca por nombre o filtra los casos pendientes.

Elige la verificación automática y revisa el número de solicitudes antes de confirmar. Las decisiones aceptadas pueden actualizar el libro de inmediato. Lee el informe. Vuelve a verificar los casos dudosos o solo uno desde su ficha. Usa la comprobación ampliada cuando más citas puedan resolver la duda.

Abre la ficha y lee cada cita en contexto. Distingue a quien habla, actúa y recibe el mensaje. Acepta o descarta pruebas, ajusta concordancia, número y pronombres y guarda. Limita las excepciones a capítulos o pasajes concretos. Si dudas, pospón la decisión para evitar aplicar una regla a la persona equivocada.

Abre el contexto de personajes desde el libro o el editor. Elige fragmento y personaje. Compara datos incluidos, origen, omisiones y bloque usado para el borrador. El control previo solo confirma el contenido de la solicitud. Un resultado en caché no genera otra solicitud. Para usar las fichas modificadas, inicia una traducción nueva.

![Personajes en la traducción](assets/screenshots/06-context.jpg)

Los alias, títulos heredados y cambios de indicativo pueden confundir el análisis. El programa selecciona datos aprobados para menciones visibles y puede omitir coincidencias ambiguas. Una nota del glosario tiene prioridad. El modelo puede ignorar una pista correcta o atribuir mal una frase. Revisa sobre todo los cambios de interlocutor.

## Pausar, detener y recuperar

La pausa se aplica al terminar la parte actual. Reanuda en la misma ventana. Para detener la preparación solicita la parada y espera la confirmación y el guardado de la respuesta en curso. El porcentaje puede permanecer fijo mientras responde el modelo. Cerrar antes puede perder esa respuesta.

Tras una desconexión consulta el historial del proveedor antes de reenviar. Aplica las decisiones guardadas de las fichas y continúa los lotes sin enviar por separado. Repite las solicitudes inciertas solo tras revisar los cargos. Restablece el acceso a la API y reanuda la traducción interrumpida desde el archivo.

La preparación con una API personalizada guarda localmente cada fragmento verificado, lote de decisiones y lote de traducción. Si se detiene, selecciona el mismo libro y la misma configuración, pulsa Preparar y elige Reanudar la preparación. Empezar de nuevo elimina el progreso seleccionado después de confirmarlo. El progreso con otras configuraciones se guarda por separado.

## Revisar y exportar

En la mesa de revisión, elija **Necesita revisión**. Compare el original, el borrador y el texto final. Corrija el texto a mano o pulse **Revisar fragmento automáticamente**. El proveedor decide qué cambios aceptar y el programa guarda el resultado de inmediato. Con **Revisar todo automáticamente (API)** se revisan todos los fragmentos pendientes que tengan correcciones aplicables. También puede generar dos o tres alternativas y elegir una.

En Control de calidad, pulse la flecha junto a cada prueba que quiera ejecutar. Resuelva los problemas graves y guarde los cambios. Copie el texto o expórtelo en TXT, PDF o EPUB. En el archivo local puede abrir, continuar, descargar o eliminar las traducciones guardadas.

![Mesa de revisión](assets/screenshots/04-review-editor.jpg)

En el gestor exporta términos guardados o previsualiza la importación de TXT, TSV o CSV. Intercambia las fichas aparte en JSON para el mismo libro o serie y par de idiomas. Revisa los registros antes de importar. Las fichas pueden contener citas. Importa y guarda los ajustes por separado y vuelve a introducir las claves.

## Compilar desde el código fuente

Para usar el código fuente, instala Python 3.10 o posterior y ejecuta `python launch.py` en la carpeta del proyecto. Para usar la API sin Ollama, ejecuta `python launch.py --external-api`. El primer inicio requiere internet para instalar dependencias. Reserva memoria y espacio en disco según los modelos locales.

Para crear la versión de Windows x64 necesitas Python 3.12 o posterior, pip 25.3 o posterior y el compilador C# de .NET Framework. Ejecuta el siguiente comando en la carpeta del proyecto.

```powershell
python portable/build.py --zip
```

La carpeta dist contiene el archivo y su SHA-256. La guía de la aplicación ofrece cuatro recorridos detallados.

[Portable](portable/PORTABLE.md) · [GitHub Issues](https://github.com/Zeeksun/TolmachEX-API-Translate/issues) · [SECURITY](SECURITY.md) · [CHANGELOG](CHANGELOG.md) · [AGPL-3.0-only](LICENSE) · [DISCLAIMER](DISCLAIMER.md)

TolmachEX © 2026 [Zeeksun](https://github.com/Zeeksun) · [Tolmach Book Translator](https://github.com/KazKozDev/book-translator) © 2024–2026 Artem Kazakov Kozlov (KazKozDev)
