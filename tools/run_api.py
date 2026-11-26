import os
import argparse
import uvicorn
import yaml
from pydantic import ValidationError
from app.core.config import get_settings,config_error_message

def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument('--check-config',action='store_true',help='validate configuration without starting the API')
    args=parser.parse_args(argv)
    try: cfg=get_settings()
    except (ValidationError,yaml.YAMLError,OSError) as exc:
        raise SystemExit(config_error_message(exc)) from None
    if args.check_config:
        print('Configuration OK')
        return
    uvicorn.run('app.main:app',host=os.getenv('API_HOST',cfg.api['host']),
                port=int(os.getenv('API_PORT',cfg.api['port'])),workers=1,access_log=False)

if __name__=='__main__': main()
