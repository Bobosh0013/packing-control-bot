const SHEET_NAME = 'Заявки';
const SECRET = 'CHANGE_THIS_LONG_SECRET';

function doPost(e) {
  try {
    const data = JSON.parse(e.postData.contents || '{}');
    if (data.secret !== SECRET) return json({ok: false, error: 'forbidden'});
    const book = SpreadsheetApp.getActiveSpreadsheet();
    if (data.action === 'append_request') {
      book.getSheetByName(SHEET_NAME).appendRow(data.row || []);
      return json({ok: true});
    }
    if (data.action === 'list_organizations') {
      const reserved = ['Дашборд', 'Заявки', 'Справочник'];
      const organizations = book.getSheets()
        .map(sheet => sheet.getName())
        .filter(name => reserved.indexOf(name) === -1 && (name.indexOf('ИП ') === 0 || name.indexOf('ООО ') === 0));
      return json({ok: true, organizations: organizations});
    }
    return json({ok: false, error: 'unknown_action'});
  } catch (error) {
    return json({ok: false, error: String(error)});
  }
}

function json(value) {
  return ContentService.createTextOutput(JSON.stringify(value)).setMimeType(ContentService.MimeType.JSON);
}
