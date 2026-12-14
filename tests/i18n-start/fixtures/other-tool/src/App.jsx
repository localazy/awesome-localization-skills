import {useTranslation} from "react-i18next";
export const App = () => { const {t} = useTranslation(); return <nav>{t("nav.home")}</nav>; };
