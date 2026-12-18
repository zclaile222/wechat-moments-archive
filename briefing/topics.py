"""Offline semantic matching. Source excerpts are copied verbatim, never synthesized."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re

DEFAULT = """采购与求助 | 谁有靠谱供应商推荐，需要采购一批物料；请发报价和交货周期；想找能做这个项目的团队
合作招募 | 寻找合作伙伴一起拓展业务；招代理商经销商，渠道合作；寻找合伙人共同创业
产品与门店 | 新品上架开始预售；门店开业、试营业；发布产品升级与服务调整
活动安排 | 邀请参加线下活动展览；分享会报名，确定开始时间地点；培训课程改期或取消
招聘求职 | 公司招聘新同事，岗位要求和薪资待遇；求职找工作投简历
生活分享 | 旅行美食和日常随手拍；和家人朋友一起过周末；生活感悟和心情记录"""
RULES = {
    "采购与求助":r"采购|求购|求推荐|想买|(?:找|有没有).{0,12}(供应商|厂家|工厂|师傅)|跪求|求助|谁(有|能)|询价|请.{0,6}报价",
    "合作招募":r"寻.{0,5}合作|渠道伙伴|招.{0,6}(经销商|代理商|合伙人)|招商|异业合作",
    "产品与门店":r"上线|上新|新品|开业|试营业|开张|上架|预售|新店|到货|发售",
    "活动安排":r"报名|展会|交流会|分享会|沙龙|体验课|工作坊|展览|试喝|座谈会",
    "招聘求职":r"招聘|招人|诚聘|求职|找工作|简历|招一名|急招|物色.{1,18}加入",
    "生活分享":r"家人|生日快乐|旅行|随手拍|晚安|感恩|风景|散步|日落|周末愉快"
}
WEIGHTS={"model_int8.onnx":"b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5",
         "tokenizer.json":"48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"}

def parse_topics(text):
    out={}
    for line in text.splitlines():
        if not line.strip():continue
        name,sep,examples=line.partition("|")
        name=name.strip()
        examples=[e.strip() for e in re.split("[；;]",examples) if e.strip()]
        if not sep or not name or not examples or name in out or name=="其他" or len(name)>20:
            raise ValueError("每行使用不重复的主题名 | 例句一；例句二。主题名不超过 20 字，“其他”保留给未归类记录")
        if len(examples)>8 or any(len(e)>200 for e in examples):
            raise ValueError("每个主题最多 8 条例句，每条不超过 200 字")
        out[name]=examples
    if not 1<=len(out)<=20: raise ValueError("请设置 1 到 20 个关注主题")
    return out

@dataclass(frozen=True)
class Analysis:
    topic:str
    excerpt:str
    method:str
    flags:str
    match:float

class Encoder:
    def __init__(self):
        folder=Path(__file__).resolve().parent/"model"
        for file,key in WEIGHTS.items():
            with (folder/file).open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=key:
                    raise ValueError("模型文件校验未通过")
        os.environ["TOKENIZERS_PARALLELISM"]="false"
        os.environ["HF_HUB_OFFLINE"]="1"
        import onnxruntime as ort
        import numpy as np
        from tokenizers import Tokenizer
        ort.disable_telemetry_events()
        opts=ort.SessionOptions()
        # This may be the process's first ORT session, before OCR is loaded.
        opts.add_session_config_entry("session.set_denormal_as_zero","1")
        opts.intra_op_num_threads=min(4,os.cpu_count() or 1)
        opts.inter_op_num_threads=1
        self.np=np
        self.model=ort.InferenceSession(str(folder/"model_int8.onnx"),sess_options=opts,providers=["CPUExecutionProvider"])
        self.tokenizer=Tokenizer.from_file(str(folder/"tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=240)
        self.tokenizer.enable_padding()

    def encode(self,texts):
        np=self.np
        result=[]
        for start in range(0,len(texts),16):
            tokens=self.tokenizer.encode_batch(texts[start:start+16])
            feed={k:np.array([getattr(t,attr) for t in tokens],dtype=np.int64) for k,attr in
                  (("input_ids","ids"),("token_type_ids","type_ids"),("attention_mask","attention_mask"))}
            vectors=self.model.run(["last_hidden_state"],feed)[0][:,0,:]
            result.append(vectors / np.maximum(np.linalg.norm(vectors,axis=1,keepdims=True),1e-9))
        return np.concatenate(result,axis=0)

@lru_cache(maxsize=1)
def encoder():
    return Encoder()

class Matcher:
    def __init__(self,topics=DEFAULT,local_ai=True):
        self.topics=parse_topics(topics)
        self.labels=[]
        examples=[]
        for name,lines in self.topics.items():
            self.labels.extend([name]*len(lines))
            examples.extend(lines)
        self.model=None
        self.mode="本地规则"
        if local_ai:
            try:
                core=encoder()
                self.prototypes=core.encode(examples)
                self.model=core
                self.mode="本地 BGE · 语义与规则"
            except Exception:
                self.mode="模型不可用 · 仅规则"
        self.version=hashlib.sha256(("v3.1"+topics+self.mode).encode()).hexdigest()

    def analyze(self,text):
        text=text.strip()
        flags=[]
        if re.search(r"已(经)?(找到|解决|招满|满员|截止|结束|售罄)|取消|不再(需要|招聘|收)|暂停|截止报名|停止招|无需推荐|暂不(考虑|采购)|勿扰",text):
            flags.append("有结束或否定表述")
        if re.search(r"延期|变更|改到|改期|推迟|调整至",text):
            flags.append("有变更表述")
        if not text:
            return Analysis("其他","","无正文","无可分类文字",0)
        parts=[s.strip() for s in re.split(r"(?<=[。！？!?])|\r?\n",text) if s.strip()]
        parts=[s for s in parts if len(s)>=4] or [text]
        if len(parts)>14 or any(len(s)>220 for s in parts):
            flags.append("长文采样")
        if len(parts)>14: parts=parts[:10]+parts[-4:]
        parts=[p[:220] for p in parts]
        best=(-1,"其他",0,0.0,False)
        scores=self.model.encode(parts) @ self.prototypes.T if self.model else None
        for i,part in enumerate(parts):
            for name,examples in self.topics.items():
                direct=bool(name in part or (name in RULES and re.search(RULES[name],part))
                            or any(len(e)>=2 and e in part for e in examples))
                similarity=max((float(scores[i,j]) for j,n in enumerate(self.labels) if n==name),default=0) if scores is not None else 0
                weighted=similarity+(.38 if direct else 0)
                if weighted>best[0]:best=(weighted,name,i,similarity,direct)
        _,name,i,score,direct=best
        if not direct and score<.605:
            name="其他"
            i=0
        method="关键词" if direct else ("语义候选" if name!="其他" else "未归类")
        if name=="其他":score=0
        excerpt=text if len(text)<=128 else parts[i]
        if len(excerpt)>128:excerpt=excerpt[:127]+"…"
        return Analysis(name,excerpt,method," · ".join(flags),round(score,3))

