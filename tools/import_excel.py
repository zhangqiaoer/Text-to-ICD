"""命令行工具：校验并导入 ICD 疾病/手术 Excel 编码表。"""

import argparse
from tools.client import submit

if __name__=='__main__':
    p=argparse.ArgumentParser(description='经 API 单一写入入口导入 Excel；API 必须已启动')
    p.add_argument('path',help='API 服务端项目相对路径或 data 下的绝对路径')
    p.add_argument('--version',default='湖北2.0')
    p.add_argument('--mode',choices=['incremental','replace'],default='incremental')
    a=p.parse_args()
    submit('import',{'path':a.path,'source_version':a.version,'mode':a.mode})
