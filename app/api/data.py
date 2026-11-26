from fastapi import APIRouter,Request,Depends
from app.core.security import admin_access,user_access
from app.core.errors import ServiceError
from app.models.schemas import ImportRequest,RebuildRequest,CodingType

router=APIRouter(prefix='/api/v1/data')

@router.post('/import',dependencies=[Depends(admin_access)],status_code=202)
def import_data(body:ImportRequest,request:Request):
    s=request.app.state.services
    root=s.settings.path(s.settings.data['import_root']).resolve()
    path=s.settings.path(body.path).resolve()
    if not path.is_relative_to(root) or path.suffix.lower()!='.xlsx' or not path.is_file():
        raise ServiceError('invalid_import_path','只允许导入 data.import_root 下已有的 .xlsx 文件',422)
    return s.tasks.submit('import',lambda:s.import_excel(path,body.source_version,body.mode))

@router.post('/rebuild',dependencies=[Depends(admin_access)],status_code=202)
def rebuild(body:RebuildRequest,request:Request):
    s=request.app.state.services
    version=body.source_version or s.settings.data['source_version']
    return s.tasks.submit('rebuild',lambda:s.rebuild(version,body.coding_type,body.incremental))

@router.get('/tasks/{task_id}',dependencies=[Depends(admin_access)])
def task(task_id:str,request:Request):
    result=request.app.state.services.meta.task(task_id)
    if not result: raise ServiceError('task_not_found','任务不存在',404)
    return result

@router.get('/statistics',dependencies=[Depends(user_access)])
def statistics(request:Request):
    s=request.app.state.services
    return {**s.meta.statistics(),'indexes':{k:s.vectors.status(k,s.settings.data['source_version']) for k in ['disease','procedure']}}

@router.get('/version-mapping/{kind}/{code}',dependencies=[Depends(user_access)])
def version_mapping(kind:CodingType,code:str,source_version:str,target_version:str,request:Request):
    rows=request.app.state.services.meta.convert_version(kind,code,source_version,target_version)
    return {'records':rows,'status':'conflict' if len({r['target_code'] for r in rows})>1 else 'mapped' if rows else 'missing',
            'purpose':'cross_version_only'}
