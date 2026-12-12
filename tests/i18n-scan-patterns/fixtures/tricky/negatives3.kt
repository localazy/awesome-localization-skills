class B {
    fun show(count: Int, name: String) {
        binding.a.text = getString(R.string.items, count)
        binding.b.text = "${item.name}"
        binding.c.text = name
        Log.d("TAG", "count=" + count)
        val key = "item_" + name
    }
}
@Composable fun Greeting(name: String) { Text(stringResource(R.string.hi, name)); Text("$count") }
