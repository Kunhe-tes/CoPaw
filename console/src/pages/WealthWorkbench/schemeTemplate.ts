export function getSchemeTemplateId() {
  const id = window.__env__?.wealthSchemeTemplateId;
  return typeof id === "number" && Number.isSafeInteger(id) && id > 0
    ? id
    : 337;
}
