"""命令行工具：导入编码库 Excel 并构建全量检索/向量索引。"""

import argparse
from tools.client import submit

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--version',default='湖北2.0')
    p.add_argument('--type',choices=['all','disease','procedure'],default='all')
    p.add_argument('--full',action='store_true')
    a=p.parse_args()
    submit('rebuild',{'source_version':a.version,'coding_type':a.type,'incremental':not a.full})
