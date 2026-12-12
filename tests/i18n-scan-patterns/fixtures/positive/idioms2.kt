class A {
    fun show(count: Int, name: String) {
        title = "Settings"
        binding.count.text = "You have " + count + " items"
        binding.count2.text = "You have $count items"
    }
}
@Composable fun Greeting(name: String) { Text("Hello $name") }
