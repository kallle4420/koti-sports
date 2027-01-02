# koti-sports

Koti-TV-launcherin urheiludatan päivitys: otteluohjelmat, tulokset, sarjataulukot ja pörssit
(ESPN, Euroliiga, liiga.fi, basket.fi, ONE Championshipin kalenteri, TheSportsDB; The Odds API varalla). Ajetaan GitHub Actionsissa klo 1 ja 13 Suomen aikaa
(`.github/workflows/update_sports.yml`), ja tulos päivitetään gistiin, josta sovellus lukee sen.

Tarvittavat salaisuudet (Settings → Secrets and variables → Actions): `ODDS_API_KEY`, `GIST_TOKEN`, `GIST_ID`.

Vain Pythonin vakiokirjasto.
