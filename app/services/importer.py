import hashlib
import re
from openpyxl import load_workbook
from app.repositories.metadata import digest
from app.core.errors import ServiceError
from app.core.logging import event

def cell_text(cell,code=True):
    value = cell.value
    if value is None: return ''
    if cell.data_type == 'f':
        raise ValueError('公式单元格不能作为原始编码，须先导出为文本值')
    if isinstance(value, (int, float)):
        if not code: return str(value)
        # Recover leading/trailing zeros only when the Excel number format is explicit.
        fmt = cell.number_format
        if fmt == '@': return str(value)
        if re.fullmatch(r'0+(\.0+)?', fmt):
            before, _, after = fmt.partition('.')
            return f'{value:0{len(before) + (len(after)+1 if after else 0)}.{len(after)}f}'
        # General numeric codes have already lost formatting; never guess.
        raise ValueError(f'数字型单元格缺少明确文本格式: {cell.coordinate}')
    return str(value).strip()

class ExcelImporter:
    def __init__(self, repository, missing_primary_code='use_additional_code'):
        self.repo = repository
        self.missing_primary_code=missing_primary_code

    def run(self, path, version, mode='incremental'):
        path = path.resolve()
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        workbook = load_workbook(path, read_only=True, data_only=False)
        records, mappings, failures = [], [], []
        report = {'total': 0, 'success': 0, 'failed': 0, 'duplicates': 0, 'sheets': {},'source_warnings':[]}
        seen = set()
        try:
            for sheet in workbook:
                kind = 'procedure' if '手术' in sheet.title else 'disease' if '疾病' in sheet.title else None
                if not kind: continue
                is_mapping = '新增' in sheet.title
                header = None
                count = 0
                for row_number, row in enumerate(sheet.iter_rows(), 1):
                    values = [str(c.value).strip() if c.value is not None else '' for c in row]
                    if header is None:
                        required = (['操作码','操作名'] if kind=='procedure' else ['诊断码','诊断名']) if is_mapping else (['手术编码','手术名称'] if kind == 'procedure' else ['诊断编码','诊断名称'])
                        if all(v in values for v in required): header = {v: i for i, v in enumerate(values) if v}
                        continue
                    if not any(values): continue
                    report['total'] += 1
                    try:
                        def get(name): return cell_text(row[header[name]],code='码' in name) if name in header else ''
                        if is_mapping:
                            code, name = (get('操作码'),get('操作名')) if kind=='procedure' else (get('诊断码'),get('诊断名'))
                            if not code and get('附加码') and self.missing_primary_code=='use_additional_code':
                                code=get('附加码')
                                report['source_warnings'].append({'sheet':sheet.title,'row':row_number,'code_field':'附加码'})
                            target_version = '3.0' if kind == 'procedure' else '2.0'
                            target_code = get(target_version + ('编码' if kind == 'procedure' else '疾病编码'))
                            target_name = get(target_version + ('名称' if kind == 'procedure' else '疾病名称'))
                            if not code or not name or not target_code: raise ValueError('跨版本映射缺少编码或名称')
                            raw = {k: get(k) for k in header}
                            m = {'id': digest([kind,version,str(path),sheet.title,row_number,raw]), 'coding_type':kind,
                                 'source_version':version, 'target_version':target_version,'source_code':code,
                                 'source_name':name,'target_code':target_code,'target_name':target_name,
                                 'raw_json':__import__('json').dumps(raw,ensure_ascii=False),'source_file':str(path),
                                 'sheet':sheet.title,'row_number':row_number}
                            mappings.append(m)
                        else:
                            code = get('手术编码' if kind == 'procedure' else '诊断编码')
                            raw_code=code
                            code_field='clinical_code'
                            if not code and get('附加码') and self.missing_primary_code=='use_additional_code':
                                code=get('附加码')
                                code_field='additional_code'
                                report['source_warnings'].append({'sheet':sheet.title,'row':row_number,'code_field':'附加码'})
                            name = get('手术名称' if kind == 'procedure' else '诊断名称')
                            if not code or not name: raise ValueError('缺少临床编码或名称')
                            content = {'coding_type':kind, 'source_version':version,'clinical_code':code,
                                       'clinical_name':name,'additional_code':get('附加码'),
                                       'insurance_code':get('医保对应码'),'insurance_name':get('医保对应名称'),'notes':get('备注'),
                                       'raw_clinical_code':raw_code,'code_field':code_field}
                            rid = digest(content)
                            if rid in seen: report['duplicates'] += 1
                            seen.add(rid)
                            records.append(({'id':rid, **content}, (str(path),sheet.title,row_number,file_hash)))
                        count += 1
                        report['success'] += 1
                    except ValueError as exc:
                        failures.append({'sheet':sheet.title,'row':row_number,'reason':str(exc)})
                if header is None: raise ServiceError('invalid_excel_header', f'未识别工作表表头: {sheet.title}', 422)
                report['sheets'][sheet.title] = count
            if len(report['sheets']) != 4: raise ServiceError('invalid_workbook', '需要两个完整库及两个新增映射表', 422)
            report['failed'] = len(failures)
            report['failures'] = failures
            if failures:
                # Atomic import: partial snapshots cannot silently erase good records.
                report['committed'] = False
                return report
            self.repo.import_rows(records, mappings, str(path), version, mode)
            report['committed'] = True
            report['unique_records'] = len(seen)
            report['conflicts'] = [x for x in self.repo.statistics()['conflicts'] if x['source_version']==version]
            event('data_import', total=report['total'], failed=report['failed'], conflicts=len(report['conflicts']))
            return report
        finally: workbook.close()
