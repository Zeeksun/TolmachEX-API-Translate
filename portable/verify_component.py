"""Exercise the same CPU loaders as the application before accepting an install."""

import site
import sys
from pathlib import Path


def verify(group):
    if group == 'neural-runtime':
        import torch
        from comet import load_from_checkpoint
        from gliner import GLiNER
        from sentence_transformers import SentenceTransformer
        from transformers import pipeline

        assert all(callable(value) for value in (load_from_checkpoint, GLiNER, SentenceTransformer, pipeline))
        assert (torch.tensor([2]) + 3).item() == 5
    elif group == 'local-glossary':
        from build_glossary import load_embedder, load_ner

        load_ner('urchade/gliner_multi-v2.1', 'cpu').predict_entities('Alice met Bob.', ['person'])
        load_embedder('BAAI/bge-m3', 'cpu').encode(['Alice met Bob.'])
    else:
        from quality_tests import QualityTests

        if group == 'labse':
            QualityTests._get_labse_model().encode(['Alice met Bob.'])
        elif group == 'language-id':
            QualityTests._get_language_id_pipeline()('Alice met Bob.')
        elif group == 'comet':
            from comet import load_from_checkpoint
            from huggingface_hub import snapshot_download

            model = Path(snapshot_download(repo_id=QualityTests.COMET_KIWI_MODEL))
            load_from_checkpoint(str(model / 'checkpoints' / 'model.ckpt'))


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
    site.addsitedir(sys.argv[2])
    verify(sys.argv[1])
