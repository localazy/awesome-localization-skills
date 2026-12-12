// True negatives: none of this is user-facing copy.
import Button from "@ui/button";
const cls = "btn btn-primary" + " " + "btn-lg";
const url = "https://example.com/api/v1/users";
export const A = () => (
  <div className={cls} data-role="admin" id="main-content" role="dialog">
    <img src="/a.png" alt="" />
    <Icon name="chevron-down" />
    <span>{count}</span>
    <span>{a > b ? <X /> : <Y />}</span>
    <input type="text" name="email" value="x" />
    <pre>raw text kept</pre>
    <p>{t('a.b')}</p>
    <p>{/* Remove me */}</p>
    <p> </p>
    <span>&nbsp;</span>
    <b>42</b>
    <p>Ignore this one</p> {/* i18n-ignore */}
  </div>
);
log("deployment finished in production");
const cfg = { mode: "dark", label: "primary", type: "submit", title: t("x.y") };
fetch("/api/users", { method: "POST" });
