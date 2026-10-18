
import os
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
from pathlib import Path
import chromadb
from chromadb.utils import embedding_functions

def build_code_database():
    print("正在初始化本地代码向量数据库...")
    
    # 以当前文件的位置确定项目根目录。
    
    
    
    root_dir = Path(__file__).resolve().parent.parent
    
    db_path = root_dir / "code_db"
    plugins_dir = root_dir / "plugins"
    
    print(f"已锁定项目根目录: {root_dir}")
    print(f"正在扫描插件库: {plugins_dir}")

    client = chromadb.PersistentClient(path=str(db_path))
    
    sentence_transformer_ef = embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name="paraphrase-multilingual-MiniLM-L12-v2"
    )
    
    collection = client.get_or_create_collection(
        name="niannian_plugins", 
        embedding_function=sentence_transformer_ef
    )
    
    # 清空旧数据（确保每次重新扫描都是最新的代码）
    existing_docs = collection.get()
    if existing_docs['ids']:
        collection.delete(ids=existing_docs['ids'])

    if not plugins_dir.exists():
        print(f"错误: 找不到 {plugins_dir} 文件夹！")
        return

    chunk_size = 300 
    overlap = 150    
    
    doc_id = 0
    for filepath in plugins_dir.rglob("*.py"):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read()
                
            start = 0
            while start < len(content):
                end = start + chunk_size
                chunk = content[start:end]
                
                collection.add(
                    documents=[chunk],
                    metadatas=[{"source": filepath.name}],
                    ids=[f"doc_{doc_id}"]
                )
                doc_id += 1
                start += (chunk_size - overlap)
                
            print(f"已将 {filepath.name} 编入 AI 知识库。")
        except Exception as e:
            print(f"读取文件 {filepath.name} 时出错: {e}")
            
    print(f"✅ 扫描完成！共将 {doc_id} 个代码片段存入本地向量数据库。")

if __name__ == "__main__":
    build_code_database()
    input("按回车键退出...")