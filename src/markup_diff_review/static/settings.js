// 設定ページ往復時だけ、送信前の入力値を同じ戻り先へ一度復元する。
// 比較データを外部送信せず、既存の比較結果URLと冪等性IDは変更しない。
const settingsDraftKey = "markup-diff-review-settings-draft";
const settingsDraftFields = ["comparison_mode", "old_site", "new_site", "adoc_file", "git_repository", "before_ref", "after_ref", "db_path", "user"];
for (const link of document.querySelectorAll("[data-settings-link]")) {
  link.addEventListener("click", () => {
    if (!(compareForm instanceof HTMLFormElement) || !(link instanceof HTMLAnchorElement)) return;
    const values = {};
    for (const input of compareForm.querySelectorAll("input")) {
      if (!(input instanceof HTMLInputElement) || !settingsDraftFields.includes(input.name)) continue;
      if (input.type !== "radio" || input.checked) values[input.name] = input.value;
    }
    try {
      sessionStorage.setItem(settingsDraftKey, JSON.stringify({
        returnTo: new URL(link.href).searchParams.get("return_to"), values,
      }));
    } catch { /* storageが使えない場合も、サーバーの比較状態へ戻れる。 */ }
  });
}
if (compareForm instanceof HTMLFormElement) {
  try {
    const draft = JSON.parse(sessionStorage.getItem(settingsDraftKey) || "null");
    if (draft && typeof draft.returnTo === "string" && new URL(draft.returnTo, location.href).href === location.href && draft.values && typeof draft.values === "object") {
      sessionStorage.removeItem(settingsDraftKey);
      for (const input of compareForm.querySelectorAll("input")) {
        if (!(input instanceof HTMLInputElement) || !settingsDraftFields.includes(input.name)) continue;
        // 生成済みサイト専用になったフォームのhidden比較方式は維持する。
        if (input.name === "comparison_mode" && input.type !== "radio") continue;
        const value = draft.values[input.name];
        if (typeof value !== "string") continue;
        if (input.type === "radio") input.checked = input.value === value;
        else input.value = value;
      }
      updateComparisonMode();
    }
  } catch { /* 壊れた一時値は比較フォームへ適用しない。 */ }
}
for (const input of document.querySelectorAll('.settings-page input[role="switch"]:not(:disabled)')) {
  input.addEventListener("change", () => {
    if (input instanceof HTMLInputElement && input.nextElementSibling) {
      input.nextElementSibling.textContent = input.checked ? "ON" : "OFF";
    }
    const saved = document.querySelector(".settings-saved");
    if (saved instanceof HTMLElement) saved.hidden = true;
  });
}
