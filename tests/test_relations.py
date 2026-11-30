# Rasd - اختبارات نظام شجرة الملفات المرتبطة (relation_store + relation_layout + i18n)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402

import storage  # noqa: E402
import relation_store as rstore  # noqa: E402
import relation_layout as rlayout  # noqa: E402
import i18n  # noqa: E402


class RelationMindmapTests(unittest.TestCase):
    def setUp(self):
        rstore.ensure_relation_schema()
        self.proj = f'ProjRel_{os.getpid()}_{id(self)}'
        self.proj_dir = (storage.LOG / self.proj).resolve()
        self.proj_dir.mkdir(parents=True, exist_ok=True)
        (self.proj_dir / 'sub').mkdir(exist_ok=True)

        self.f_arch = self.proj_dir / 'معماري_دور1.dwg'
        self.f_boq = self.proj_dir / 'حصر_كميات.xlsx'
        self.f_spec = self.proj_dir / 'المواصفات.pdf'
        self.f_sub = self.proj_dir / 'sub' / 'تقرير_اعتماد.docx'
        for f in (self.f_arch, self.f_boq, self.f_spec, self.f_sub):
            f.write_text('sample content', encoding='utf-8')

    def tearDown(self):
        for t in rstore.list_trees(self.proj):
            rstore.delete_tree(t['tree_id'])

    def test_independent_trees_sharing_same_file(self):
        # نفس الملف (f_boq) يظهر في شجرتين مختلفتين بشكل مستقل تمامًا
        t1 = rstore.create_tree(
            self.proj,
            'شجرة اللوحات المعمارية',
            root_file_path=self.f_arch,
            linked_items=[(self.f_boq, 'يُحدّث'), (self.f_spec, 'مبني على')],
        )
        t2 = rstore.create_tree(
            self.proj,
            'شجرة المستخلصات',
            root_file_path=self.f_boq,
            linked_items=[{'file_path': self.f_sub, 'relation_type': 'مرفق مع', 'direction': 'out', 'note': 'نسخة معتمدة'}],
        )
        self.assertNotEqual(t1, t2)

        tree1 = rstore.get_tree(t1)
        tree2 = rstore.get_tree(t2)
        self.assertEqual(len(tree1['nodes']), 3)
        self.assertEqual(len(tree1['edges']), 2)
        self.assertEqual(len(tree2['nodes']), 2)
        self.assertEqual(len(tree2['edges']), 1)

        # كلا الشجرتين تحتويان على f_boq بمعرّفات node_id مستقلة
        boq_n1 = next(n for n in tree1['nodes'] if n['name'] == self.f_boq.name)
        boq_n2 = next(n for n in tree2['nodes'] if n['name'] == self.f_boq.name)
        self.assertNotEqual(boq_n1['node_id'], boq_n2['node_id'])

        # تحريك وحذف العقدة من الشجرة الأولى لا يؤثر إطلاقًا على الشجرة الثانية
        rstore.update_node_position(boq_n1['node_id'], 120.5, -40.0)
        rstore.update_node_position(boq_n2['node_id'], -300.0, 80.0)
        rstore.delete_node(t1, boq_n1['node_id'])

        self.assertEqual(len(rstore.get_tree(t1)['nodes']), 2)
        tree2_after = rstore.get_tree(t2)
        self.assertEqual(len(tree2_after['nodes']), 2)
        boq_n2_after = next(n for n in tree2_after['nodes'] if n['name'] == self.f_boq.name)
        self.assertAlmostEqual(boq_n2_after['x'], -300.0)
        self.assertAlmostEqual(boq_n2_after['y'], 80.0)

        # البحث عن الأشجار التي يظهر فيها f_boq
        found = rstore.trees_for_file(self.proj, self.f_boq)
        self.assertEqual([t['tree_id'] for t in found], [t2])

    def test_crud_root_reassignment_and_edge_updates(self):
        tid = rstore.create_tree(self.proj, 'شجرة التصميم', root_file_path=self.f_arch)
        tree = rstore.get_tree(tid)
        root_id = tree['root_node_id']

        n_boq = rstore.add_node(tid, self.f_boq)
        # منع تكرار نفس الملف داخل نفس الشجرة
        self.assertEqual(rstore.add_node(tid, self.f_boq), n_boq)

        eid = rstore.add_edge(tid, root_id, n_boq, relation_type='مرتبط بـ', note='مراجعة أولية')
        # تعديل نوع العلاقة وعكس الاتجاه
        rstore.update_edge(eid, relation_type='يُحدّث', note='بعد التعديل', reverse=True)
        tree = rstore.get_tree(tid)
        edge = tree['edges'][0]
        self.assertEqual(edge['source_id'], n_boq)
        self.assertEqual(edge['target_id'], root_id)
        self.assertEqual(edge['relation_type'], 'يُحدّث')
        self.assertEqual(edge['note'], 'بعد التعديل')

        # إعادة تسمية الشجرة وتعديل وصفها ووضع التخطيط
        rstore.rename_tree(tid, 'شجرة التصميم المعتمدة', description='حزمة الدور الأول')
        rstore.set_tree_layout_mode(tid, 'vertical')
        tree = rstore.get_tree(tid)
        self.assertEqual(tree['name'], 'شجرة التصميم المعتمدة')
        self.assertEqual(tree['description'], 'حزمة الدور الأول')
        self.assertEqual(tree['layout_mode'], 'vertical')

        # حذف الجذر ينقل الجذر تلقائيًا إلى العقدة المتبقية ويحذف الروابط المرتبطة به
        rstore.delete_node(tid, root_id)
        tree = rstore.get_tree(tid)
        self.assertEqual(tree['root_node_id'], n_boq)
        self.assertEqual(len(tree['edges']), 0)

    def test_search_filter_missing_detection_relink_and_rename_migration(self):
        tid = rstore.create_tree(
            self.proj,
            'اعتمادات المواد',
            root_file_path=self.f_spec,
            linked_items=[(self.f_sub, 'مرفق مع')],
        )
        # البحث بالاسم والملف والعلاقة
        self.assertEqual(len(rstore.list_trees(self.proj, query='اعتمادات')), 1)
        self.assertEqual(len(rstore.list_trees(self.proj, query='تقرير_اعتماد')), 1)
        self.assertEqual(len(rstore.list_trees(self.proj, query='مرفق مع')), 1)
        self.assertEqual(len(rstore.list_trees(self.proj, query='غير_موجود_تماما')), 0)

        # محاكاة نقل/حذف ملف واكتشاف غيابه ثم إعادة ربطه
        moved = self.proj_dir / 'sub' / 'تقرير_اعتماد_منقول.docx'
        self.f_sub.rename(moved)
        tree = rstore.get_tree(tid)
        sub_node = next(n for n in tree['nodes'] if 'تقرير_اعتماد' in n['name'])
        self.assertFalse(sub_node['exists'])

        # اختبار ترحيل إعادة التسمية
        updated = rstore.migrate_renamed_path(
            self.proj,
            str(self.f_sub),
            str(moved),
            'sub/تقرير_اعتماد.docx',
            'sub/تقرير_اعتماد_منقول.docx',
        )
        self.assertEqual(updated, 1)
        tree_after = rstore.get_tree(tid)
        sub_after = next(n for n in tree_after['nodes'] if n['node_id'] == sub_node['node_id'])
        self.assertTrue(sub_after['exists'])
        self.assertEqual(sub_after['name'], 'تقرير_اعتماد_منقول.docx')

        # اختبار relink_node_file اليدوي
        rstore.relink_node_file(sub_node['node_id'], self.f_boq)
        relinked = next(n for n in rstore.get_tree(tid)['nodes'] if n['node_id'] == sub_node['node_id'])
        self.assertEqual(relinked['name'], self.f_boq.name)
        self.assertTrue(relinked['exists'])

    def test_json_roundtrip_legacy_import_and_project_backup(self):
        tid = rstore.create_tree(
            self.proj,
            'مخطط التسليم',
            root_file_path=self.f_arch,
            linked_items=[(self.f_boq, 'مبني على'), (self.f_spec, 'يعتمد على')],
        )
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / 'tree.json'
            rstore.export_tree_json(tid, out_json)
            data = json.loads(out_json.read_text(encoding='utf-8'))
            self.assertEqual(data['tree_id'], tid)
            self.assertEqual(len(data['nodes']), 3)
            self.assertEqual(len(data['edges']), 2)

            imported_tid = rstore.import_tree_json(self.proj, out_json, preserve_ids=False)
            self.assertNotEqual(imported_tid, tid)
            imported = rstore.get_tree(imported_tid)
            self.assertEqual(imported['name'], 'مخطط التسليم')
            self.assertEqual(len(imported['nodes']), 3)
            self.assertEqual(len(imported['edges']), 2)

        # اختبار النسخ الاحتياطي والاستعادة
        exported_all = rstore.export_project_trees(self.proj)
        self.assertEqual(len(exported_all), 2)
        for item in rstore.list_trees(self.proj):
            rstore.delete_tree(item['tree_id'])
        self.assertEqual(len(rstore.list_trees(self.proj)), 0)
        restored = rstore.restore_project_trees(self.proj, exported_all, mode='overwrite')
        self.assertEqual(restored, 2)
        self.assertEqual(len(rstore.list_trees(self.proj)), 2)

        # اختبار استيراد الروابط القديمة (file_links)
        with storage.connect() as c:
            p1, p2 = sorted((str(self.f_arch), str(self.f_spec)))
            c.execute('INSERT OR IGNORE INTO file_links(project, path1, path2) VALUES(?,?,?)', (self.proj, p1, p2))
        legacy_ids = rstore.import_from_legacy_links(self.proj)
        self.assertEqual(len(legacy_ids), 1)
        leg_tree = rstore.get_tree(legacy_ids[0])
        self.assertEqual(len(leg_tree['nodes']), 2)
        self.assertEqual(len(leg_tree['edges']), 1)

    def test_layout_curves_highlight_and_png_export(self):
        tid = rstore.create_tree(
            self.proj,
            'شجرة التنسيق الهندسي',
            root_file_path=self.f_arch,
            linked_items=[(self.f_boq, 'يُحدّث'), (self.f_spec, 'مبني على'), (self.f_sub, 'مرفق مع')],
        )
        tree = rstore.get_tree(tid)

        # تخطيط أفقي (RTL) ورأسي بدون تداخل بين العقد
        pos_h = rlayout.compute_layout(tree, mode='horizontal', force=True, rtl=True)
        pos_v = rlayout.compute_layout(tree, mode='vertical', force=True, rtl=True)
        self.assertEqual(len(pos_h), 4)
        self.assertEqual(len(pos_v), 4)

        coords_h = list(pos_h.values())
        for i in range(len(coords_h)):
            for j in range(i + 1, len(coords_h)):
                dx = abs(coords_h[i][0] - coords_h[j][0])
                dy = abs(coords_h[i][1] - coords_h[j][1])
                self.assertTrue(dx >= rlayout.NODE_W or dy >= rlayout.NODE_H)

        # الحفاظ على موقع يدوي لعقدة واحدة عند force=False
        root_id = tree['root_node_id']
        rstore.update_node_position(root_id, 555.0, -123.0)
        tree_manual = rstore.get_tree(tid)
        pos_keep = rlayout.compute_layout(tree_manual, mode='horizontal', force=False, rtl=True)
        self.assertEqual(pos_keep[root_id], (555.0, -123.0))

        # هندسة منحنيات بيزييه وتمييز العقد المتصلة
        n_ids = list(pos_h.keys())
        pts, mid, angle = rlayout.edge_curve_geometry(pos_h[n_ids[0]], pos_h[n_ids[1]], offset_index=0)
        self.assertGreaterEqual(len(pts), 10)
        self.assertEqual(len(mid), 2)
        self.assertIsInstance(angle, float)

        conn_nodes, conn_edges = rlayout.connected_subset(tree, root_id)
        self.assertEqual(len(conn_nodes), 4)
        self.assertEqual(len(conn_edges), 3)

        # تصدير صورة PNG فعلية والتحقق من صحتها
        with tempfile.TemporaryDirectory() as td:
            png_path = Path(td) / 'mindmap.png'
            rlayout.export_tree_png(tree, pos_h, png_path)
            self.assertTrue(png_path.is_file())
            self.assertGreater(png_path.stat().st_size, 2000)
            with Image.open(png_path) as im:
                self.assertEqual(im.format, 'PNG')
                self.assertGreater(im.width, 400)
                self.assertGreater(im.height, 250)

    def test_explorer_preview_linked_files_and_badges(self):
        # f_boq مرتبط بـ f_arch في شجرة، ومرتبط بـ f_sub في شجرة أخرى
        rstore.create_tree(
            self.proj,
            'شجرة 1',
            root_file_path=self.f_arch,
            linked_items=[(self.f_boq, 'يُحدّث')],
        )
        rstore.create_tree(
            self.proj,
            'شجرة 2',
            root_file_path=self.f_boq,
            linked_items=[(self.f_sub, 'مرفق مع')],
        )

        neighbors = rstore.linked_files_for_path(self.proj, self.f_boq)
        neighbor_names = {item['path'].name for item in neighbors}
        self.assertEqual(neighbor_names, {self.f_arch.name, self.f_sub.name})
        rel_by_name = {item['path'].name: item['relation_type'] for item in neighbors}
        self.assertEqual(rel_by_name[self.f_arch.name], 'يُحدّث')
        self.assertEqual(rel_by_name[self.f_sub.name], 'مرفق مع')

        all_paths = rstore.all_linked_paths(self.proj)
        self.assertIn(os.path.normcase(str(self.f_arch.resolve())), all_paths)
        self.assertIn(os.path.normcase(str(self.f_boq.resolve())), all_paths)
        self.assertIn(os.path.normcase(str(self.f_sub.resolve())), all_paths)
        self.assertNotIn(os.path.normcase(str(self.f_spec.resolve())), all_paths)

    def test_explorer_link_and_unlink_syncs_directly_with_trees(self):
        # الربط من الـ File Explorer ينشئ شجرة تلقائيًا ويربط الملفات بها
        tid, added = rstore.link_files_from_explorer(
            self.proj, self.f_arch, [self.f_boq, self.f_spec], relation_type='يُحدّث', tree_name='دامدجات الخيمة الجديدة'
        )
        self.assertEqual(added, 2)
        tree = rstore.get_tree(tid)
        self.assertEqual(tree['name'], 'دامدجات الخيمة الجديدة')
        self.assertEqual(len(tree['nodes']), 3)
        self.assertEqual(len(tree['edges']), 2)

        # إضافة رابط إضافي لنفس الملف بدون تحديد شجرة يستخدم نفس الشجرة تلقائيًا
        tid2, added2 = rstore.link_files_from_explorer(
            self.proj, self.f_arch, [self.f_sub], relation_type='مرفق مع'
        )
        self.assertEqual(tid2, tid)
        self.assertEqual(added2, 1)
        self.assertEqual(len(rstore.get_tree(tid)['nodes']), 4)

        # فك الربط يحذف الرابط والعقدة المعزولة من الشجرة
        removed = rstore.unlink_files_from_explorer(self.proj, self.f_arch, self.f_sub, tree_id=tid)
        self.assertEqual(removed, 1)
        self.assertEqual(len(rstore.get_tree(tid)['nodes']), 3)
        self.assertEqual(len(rstore.get_tree(tid)['edges']), 2)

    def test_merged_all_trees_and_clear_all_relations(self):
        rstore.create_tree(self.proj, 'شجرة 1', root_file_path=self.f_arch, linked_items=[(self.f_boq, 'يُحدّث')])
        rstore.create_tree(self.proj, 'شجرة 2', root_file_path=self.f_spec, linked_items=[(self.f_sub, 'مرفق مع')])
        merged = rstore.get_all_project_trees_merged(self.proj)
        self.assertIsNotNone(merged)
        self.assertEqual(merged['tree_id'], '__all__')
        self.assertEqual(len(merged['nodes']), 4)
        self.assertEqual(len(merged['edges']), 2)

        with storage.connect() as c:
            p1, p2 = sorted((str(self.f_arch), str(self.f_spec)))
            c.execute('INSERT OR IGNORE INTO file_links(project, path1, path2) VALUES(?,?,?)', (self.proj, p1, p2))

        rstore.clear_all_relations()
        self.assertEqual(rstore.list_trees(self.proj), [])
        self.assertIsNone(rstore.get_all_project_trees_merged(self.proj))
        with storage.connect() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM file_links').fetchone()[0], 0)

    def test_english_translations_for_relations(self):
        prev = i18n.get_language()
        try:
            i18n.set_language('en')
            self.assertEqual(i18n.tr('🕸  شجرة الملفات المرتبطة'), '🕸  Related Files Tree')
            self.assertEqual(i18n.tr('🕸 شجرة الملفات المرتبطة'), '🕸 Related Files Tree')
            self.assertEqual(i18n.tr('يُحدّث'), 'Updates')
            self.assertEqual(i18n.tr('مبني على'), 'Based on')
            self.assertEqual(i18n.tr('مرفق مع'), 'Attached to')
            self.assertEqual(i18n.tr('⊡ ملاءمة الشاشة'), '⊡ Fit to Screen')
        finally:
            i18n.set_language(prev)


if __name__ == '__main__':
    unittest.main()
