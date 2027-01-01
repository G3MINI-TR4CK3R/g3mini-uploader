# Bibliothèques servies par le dashboard

Le dashboard ne charge aucun script, style ni police depuis l'extérieur. Les fichiers
ci-dessous viennent des paquets officiels du registre npm, sans aucune modification.

| Bibliothèque | Version | Paquet npm (source) | Licence |
|--------------|---------|---------------------|---------|
| Bootstrap (bundle avec Popper) | 5.3.3 | `bootstrap` | MIT |
| Bootstrap Icons | 1.11.3 | `bootstrap-icons` | MIT |
| xterm.js | 5.5.0 | `@xterm/xterm` | MIT |
| xterm addon-fit | 0.10.0 | `@xterm/addon-fit` | MIT |
| SortableJS | 1.15.2 | `sortablejs` | MIT |
| Client Socket.IO | 4.7.5 | `socket.io` (dossier `client-dist`) | MIT |
| Apache ECharts | 5.5.1 | `echarts` | Apache-2.0 |
| Chart.js | 4.4.0 | `chart.js` (`dist/chart.umd.js`, déjà minifié) | MIT |

Deux composants sont inclus dans ces fichiers, avec leur licence à côté : Popper 2.11.8
(`@popperjs/core`, MIT) dans Bootstrap, `@kurkle/color` 0.3.2 (MIT) dans Chart.js.

## Mettre à jour

1. Télécharger `https://registry.npmjs.org/<paquet>/-/<nom>-<version>.tgz` hors du dépôt.
2. Comparer son empreinte sha512 au champ `dist.integrity` de
   `https://registry.npmjs.org/<paquet>/<version>`.
3. Copier les seuls fichiers utiles et la licence dans un dossier `<nom>-<version>/` neuf.
4. Changer les adresses dans `web/templates/`, supprimer l'ancien dossier.
5. Mettre à jour ce fichier, puis lancer `web/tests/test_bibliotheques.py`.

## Empreintes sha256

```
e256f01188af527e4d06d21d06fbf785ae9c50d4b328bf03cbe0ba7f0aa4228f  addon-fit-0.10.0/LICENSE
bdaefa370b1bfc42ee88d46fe6072400902a4d4b2d45cd93438dda9b23c97089  addon-fit-0.10.0/addon-fit.js
8c14611ae41ac6fd543c13349f22188eb12c69b3e59105c5eca3925a8e4eca3e  bootstrap-5.3.3/LICENSE
bf67e2c9b7974543bb18ced3a0b37f53729aaff953b442dd89a3adaf90fd93e8  bootstrap-5.3.3/LICENSE-popper.md
0833b2e9c3a26c258476c46266e6877fc75218625162e0460be9a3a098a61c6c  bootstrap-5.3.3/bootstrap.bundle.min.js
3c8f27e6009ccfd710a905e6dcf12d0ee3c6f2ac7da05b0572d3e0d12e736fc8  bootstrap-5.3.3/bootstrap.min.css
0fb3e11bd57e896c5a512afd64864d28a37de45d19835016c87ca1ad19ead969  bootstrap-icons-1.11.3/LICENSE
f643d6fe7e679f9de3e16311600c5ef5cd6b098f7a3a8828fcc29255d2b33e62  bootstrap-icons-1.11.3/bootstrap-icons.min.css
bb1de989b83970f6f4e54de1cd974c5cba55b73582da5e1b225a6d0edf029483  bootstrap-icons-1.11.3/fonts/bootstrap-icons.woff
476adf42b40325098fcfa8b36ab3e769186bb4f6ce6a249753e2e1a9c22bf99e  bootstrap-icons-1.11.3/fonts/bootstrap-icons.woff2
2859c50313bad2ba77b081410c477beaf92b60ca13a77a248d89859a6dd6ac81  chart.js-4.4.0/LICENSE-kurkle-color.md
5a0877ad6d818529be4f33009d0942cdf7e2ed7656156f4aba7308459a546030  chart.js-4.4.0/LICENSE.md
321e3a3fa98da4aaa957d10be57cbb514de0989eed8f9d726b5d05902cd01904  chart.js-4.4.0/chart.umd.js
634293835b43a6dd2094fa39182a3d9a6b9ca43b7fdb9ac354e8037af2a3093a  echarts-5.5.1/LICENSE
fa99ac3af859d0e13166906dc53a73ad34a08898da7e8ae83407275496e9e30c  echarts-5.5.1/NOTICE
e84270bd0cd5bdf60fefc26d00c2a391cb2e81f4d26a7a9ee16185a54773a3cf  echarts-5.5.1/echarts.min.js
e1211892da0b0e0585b7aebe8f98c1274fba15bafe47fa1f4ee8a7a502c06304  echarts-5.5.1/licenses/LICENSE-d3
c10d192d935165dac336ae245f9eef4c42bb37e7c6f5c5f6f7663db778122df1  socket.io-4.7.5/LICENSE
73eba16bc895fdfa454e27ecb80def31ede8d861f99e175ff93b110eabec044f  socket.io-4.7.5/socket.io.min.js
e94dfc31e800d169257569db270457c9f028440c9ccae41e7eb78b2db18f1298  sortablejs-1.15.2/LICENSE
ca68430703c4f5960e90735867c6e94d29b5a3de37107d8100e5a301007e9e6e  sortablejs-1.15.2/Sortable.min.js
b569f629d00f2626a8100df2a1798210535621e42164dfd426a6fe5aac7b0ccd  xterm-5.5.0/LICENSE
ba8e6985669488981ccf40c0cefe3aba80722cb6c92de7ad628b0bd717faf2b6  xterm-5.5.0/xterm.css
1f991ac3b4b283ebf96e60ae23a00a52765dd3a2e46fa6fdda9f1aab032f7495  xterm-5.5.0/xterm.js
```
