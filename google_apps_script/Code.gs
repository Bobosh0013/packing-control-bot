const SHEET_NAME = 'Заявки';
// Вставь сюда новый секрет. Он должен полностью совпадать с SHEETS_WEBHOOK_SECRET в BotHost.
const SECRET = 'PASTE_NEW_WEBHOOK_SECRET_HERE';

function doPost(e) {
  try {
    const data = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    if (data.secret !== SECRET) return json({ok: false, error: 'forbidden'});
    const book = SpreadsheetApp.getActiveSpreadsheet();
    if (data.action === 'append_request') {
      const sheet = book.getSheetByName(SHEET_NAME);
      if (!sheet) return json({ok: false, error: 'sheet_not_found'});
      sheet.appendRow(data.row || []);
      return json({ok: true, action: 'append_request'});
    }
    if (data.action === 'list_organizations') {
      const organizations = new Set();
      const isOrganization = name => {
        const value = String(name || '').trim();
        return value.indexOf('ИП ') === 0 || value.indexOf('ООО ') === 0;
      };

      // Основной источник: отдельные вкладки организаций.
      book.getSheets().forEach(sheet => {
        const name = sheet.getName().trim();
        if (isOrganization(name)) organizations.add(name);
      });

      // Дополнительный источник: организации, уже указанные в заявках или дашборде.
      ['Заявки', 'Дашборд'].forEach(sheetName => {
        const sheet = book.getSheetByName(sheetName);
        if (!sheet) return;
        const values = sheet.getDataRange().getDisplayValues();
        values.forEach(row => row.forEach(cell => {
          const value = String(cell || '').trim();
          if (isOrganization(value)) organizations.add(value);
        }));
      });

      return json({ok: true, organizations: Array.from(organizations).sort()});
    }
    return json({ok: false, error: 'unknown_action'});
  } catch (error) {
    return json({ok: false, error: String(error)});
  }
}

function doGet() {
  return json({ok: true, service: 'packing-control-sheets-bridge'});
}

function json(value) {
  return ContentService.createTextOutput(JSON.stringify(value)).setMimeType(ContentService.MimeType.JSON);
}
